"""Internal broker registration and consent lifecycle; vault/provider are injected.

No endpoint accepts these inputs from a browser. OAuth verification and credential
vault implementation are separate deployment gates. No tokens are stored in SQL.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from ruleledger.ingestion.connector_contract import ConnectorRejected, identifier
from ruleledger.ingestion.microsoft_access import ApprovedEmployee, DelegatedCredential
from ruleledger.persistence.connectors import _idle, _revoke


def _uuid(value):
    try:
        return str(UUID(value))
    except (TypeError, ValueError, AttributeError):
        raise ConnectorRejected('Invalid broker identifier') from None


@dataclass(frozen=True, slots=True)
class Registration:
    organization_id: str
    workspace_id: str
    request_id: str
    registration_id: str
    collection_id: str
    tenant_id: str
    identity_issuer: str

    def __post_init__(self):
        for value in (self.organization_id, self.workspace_id, self.request_id,
                      self.collection_id, self.identity_issuer):
            identifier(value)
        for name in ('registration_id', 'tenant_id'):
            object.__setattr__(self, name, _uuid(getattr(self, name)))


@dataclass(frozen=True, slots=True)
class ConsentReceipt:
    """Trusted provider verification result, never an attestation from a client."""
    registration: Registration
    employee: ApprovedEmployee
    credential_ref: str
    expires_at: datetime

    def __post_init__(self):
        if not isinstance(self.registration, Registration) or not isinstance(self.employee, ApprovedEmployee):
            raise ConnectorRejected('Invalid consent receipt')
        object.__setattr__(self, 'credential_ref', _uuid(self.credential_ref))
        if not isinstance(self.expires_at, datetime) or self.expires_at.utcoffset() is None:
            raise ConnectorRejected('Invalid consent expiry')


def _scope(reg):
    return reg.organization_id, reg.workspace_id, reg.request_id


def _lock_registration(cur, reg):
    cur.execute('''SELECT b.registration_id::text,b.collection_id,b.tenant_id::text,b.identity_issuer
        FROM microsoft_broker_registrations b JOIN connector_onboarding_requests r
        ON (r.organization_id,r.workspace_id,r.id)=(b.organization_id,b.workspace_id,b.request_id)
        WHERE (b.organization_id,b.workspace_id,b.request_id)=(%s,%s,%s) FOR UPDATE OF r''', _scope(reg))
    if cur.fetchone() != (reg.registration_id, reg.collection_id, reg.tenant_id, reg.identity_issuer):
        raise ConnectorRejected('Broker registration unavailable')


def current_cohort(cur, reg):
    """Call in a transaction; lock registration and consent rows against withdrawal."""
    _lock_registration(cur, reg)
    cur.execute('''SELECT e.subject,e.object_id::text,i.principal_id FROM microsoft_employee_consents e
        JOIN identity_bindings i ON (i.organization_id,i.issuer,i.subject)=(e.organization_id,%s,e.subject)
        JOIN principals p ON (p.organization_id,p.id)=(i.organization_id,i.principal_id)
        JOIN workspace_memberships m ON (m.organization_id,m.workspace_id,m.principal_id)=(p.organization_id,%s,p.id)
        WHERE e.organization_id=%s AND e.registration_id=%s AND e.revoked_at IS NULL
        AND e.expires_at>clock_timestamp() AND i.active AND p.active AND m.active
        ORDER BY e.subject FOR SHARE OF e,i,p,m''',
        (reg.identity_issuer,reg.workspace_id,reg.organization_id,reg.registration_id))
    rows = cur.fetchall()
    employees = tuple(ApprovedEmployee(row[0],row[1]) for row in rows)
    if not 1 <= len(employees) <= 5 or len({row[2] for row in rows}) != len(rows):
        raise ConnectorRejected('Current approved consent cohort unavailable')
    return employees


def register(connection, registration, *, enabled=False):
    if enabled is not True or not isinstance(registration, Registration):
        raise ConnectorRejected('Broker registration disabled')
    reg = registration
    with connection.transaction(), connection.cursor() as cur:
        cur.execute('''SELECT r.collection_id FROM connector_onboarding_requests r
            JOIN connector_admin_reviews d ON (d.organization_id,d.workspace_id,d.request_id)=
            (r.organization_id,r.workspace_id,r.id)
            WHERE (r.organization_id,r.workspace_id,r.id)=(%s,%s,%s) AND d.approved FOR UPDATE OF r''',
            _scope(reg))
        if cur.fetchone() != (reg.collection_id,):
            raise ConnectorRejected('Approved registration unavailable')
        cur.execute('''INSERT INTO microsoft_broker_registrations VALUES (%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (organization_id,workspace_id,request_id) DO NOTHING''',
            (*_scope(reg), reg.registration_id, reg.collection_id, reg.tenant_id, reg.identity_issuer))
        _lock_registration(cur, reg)


def record_consent(connection, receipt, *, enabled=False):
    if enabled is not True or not isinstance(receipt, ConsentReceipt):
        raise ConnectorRejected('Consent recording disabled')
    reg, employee = receipt.registration, receipt.employee
    with connection.transaction(), connection.cursor() as cur:
        _lock_registration(cur, reg)
        cur.execute('''SELECT 1 FROM identity_bindings i JOIN principals p
            ON (p.organization_id,p.id)=(i.organization_id,i.principal_id)
            JOIN workspace_memberships m ON (m.organization_id,m.principal_id)=(p.organization_id,p.id)
            WHERE i.organization_id=%s AND m.workspace_id=%s AND i.issuer=%s AND i.subject=%s
            AND i.active AND p.active AND m.active FOR SHARE OF i,p,m''',
            (reg.organization_id, reg.workspace_id, reg.identity_issuer, employee.subject))
        if not cur.fetchone():
            raise ConnectorRejected('Employee mapping unavailable')
        cur.execute('SELECT clock_timestamp()')
        if receipt.expires_at <= cur.fetchone()[0]:
            raise ConnectorRejected('Consent expired')
        cur.execute('''SELECT subject,object_id::text,revoked_at FROM microsoft_employee_consents
            WHERE organization_id=%s AND registration_id=%s''', (reg.organization_id, reg.registration_id))
        rows = cur.fetchall()
        current = next((r for r in rows if r[0] == employee.subject), None)
        if current is not None and (current[1] != employee.object_id or current[2] is not None):
            raise ConnectorRejected('Consent cannot be silently rebound or reopened')
        if current is None and len(rows) >= 5:
            raise ConnectorRejected('Pilot cohort limit')
        if any(r[0] != employee.subject and r[1] == employee.object_id for r in rows):
            raise ConnectorRejected('Duplicate employee identity')
        cur.execute('''INSERT INTO microsoft_employee_consents
            (organization_id,registration_id,subject,object_id,credential_ref,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (organization_id,registration_id,subject)
            DO UPDATE SET credential_ref=EXCLUDED.credential_ref,expires_at=EXCLUDED.expires_at,
            generation=microsoft_employee_consents.generation+1,renewal_token=NULL,renewal_until=NULL''',
            (reg.organization_id,reg.registration_id,employee.subject,employee.object_id,
             receipt.credential_ref,receipt.expires_at))


def revoke_consent(connection, registration, subject, *, enabled=False):
    if enabled is not True or not isinstance(registration, Registration):
        raise ConnectorRejected('Consent revocation disabled')
    reg = registration
    with connection.transaction(), connection.cursor() as cur:
        _lock_registration(cur, reg)
        cur.execute('''UPDATE microsoft_employee_consents SET revoked_at=clock_timestamp(),generation=generation+1,
            renewal_token=NULL,renewal_until=NULL
            WHERE organization_id=%s AND registration_id=%s AND subject=%s AND revoked_at IS NULL
            RETURNING subject''', (reg.organization_id,reg.registration_id,subject))
        if not cur.fetchone():
            return False
        # Conservative pilot policy: fence the entire connection on consent withdrawal.
        cur.execute('''UPDATE connector_connections c SET status='access_revoked',generation=c.generation+1
            FROM connector_activations a WHERE (c.organization_id,c.id)=(a.organization_id,a.connection_id)
            AND (a.organization_id,a.workspace_id,a.request_id)=(%s,%s,%s)
            AND a.broker_registration_id=%s AND c.status IN ('active','degraded') RETURNING c.id''',
            (*_scope(reg),reg.registration_id))
        row = cur.fetchone()
        if row:
            _revoke(cur,reg.organization_id,row[0])
        return True


def current_consent(connection,reg,employee):
    return connection.execute('''SELECT e.credential_ref::text,e.generation FROM microsoft_employee_consents e
                JOIN microsoft_broker_registrations b ON (b.organization_id,b.registration_id)=(e.organization_id,e.registration_id)
                JOIN identity_bindings i ON (i.organization_id,i.issuer,i.subject)=(b.organization_id,b.identity_issuer,e.subject)
                JOIN principals p ON (p.organization_id,p.id)=(i.organization_id,i.principal_id)
                JOIN workspace_memberships m ON (m.organization_id,m.workspace_id,m.principal_id)=(b.organization_id,b.workspace_id,p.id)
                WHERE (b.organization_id,b.workspace_id,b.request_id)=(%s,%s,%s) AND b.registration_id=%s
                AND b.collection_id=%s AND b.tenant_id=%s AND b.identity_issuer=%s
                AND e.subject=%s AND e.object_id=%s AND e.revoked_at IS NULL AND e.expires_at>clock_timestamp()
                AND i.active AND p.active AND m.active
                AND NOT EXISTS (SELECT 1 FROM connector_activations a JOIN connector_connections c
                    ON (c.organization_id,c.id)=(a.organization_id,a.connection_id)
                    WHERE (a.organization_id,a.workspace_id,a.request_id)=(b.organization_id,b.workspace_id,b.request_id)
                    AND (a.broker_registration_id<>b.registration_id OR c.status NOT IN ('active','degraded')))''',
                (*_scope(reg),reg.registration_id,reg.collection_id,reg.tenant_id,reg.identity_issuer,
                 employee.subject,employee.object_id)).fetchone()


class ConsentBroker:
    """DelegatedBroker adapter over current consent and an injected trusted vault reader."""
    def __init__(self, *, registration, connection_factory, read_credential, enabled=False):
        if enabled is not True or not isinstance(registration, Registration) or not callable(connection_factory) or not callable(read_credential):
            raise ConnectorRejected('Consent broker disabled')
        self._registration, self._connect, self._read = registration, connection_factory, read_credential

    def _current(self, employee):
        with self._connect() as connection:
            _idle(connection)
            return current_consent(connection,self._registration,employee)

    def credential(self, employee):
        if not isinstance(employee, ApprovedEmployee):
            return None
        try:
            row = self._current(employee)
            if not row:
                return None
            # No transaction held during vault access. Reader must verify provider token freshness.
            credential = self._read(self._registration, employee, row[0])
            if not isinstance(credential, DelegatedCredential) or (
                credential.tenant_id,credential.object_id,credential.subject
            ) != (self._registration.tenant_id,employee.object_id,employee.subject):
                return None
            return credential if self._current(employee) == row else None
        except Exception:
            return None
