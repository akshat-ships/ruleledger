"""Internal activation boundary. No HTTP route or live broker is provided."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from ruleledger.ingestion.connector_contract import ConnectorRejected, identifier
from ruleledger.ingestion.microsoft_access import ApprovedEmployee
from ruleledger.persistence.microsoft_consent import Registration, current_cohort


@dataclass(frozen=True, slots=True)
class ActivationProof:
    """Result from an explicitly configured, trusted broker; never client input."""

    organization_id: str
    workspace_id: str
    request_id: str
    collection_id: str
    tenant_id: str
    broker_registration_id: str
    identity_issuer: str
    employees: tuple[ApprovedEmployee, ...]
    verified_at: datetime

    def __post_init__(self):
        for value in (self.organization_id, self.workspace_id, self.request_id,
                      self.collection_id, self.identity_issuer):
            identifier(value)
        try:
            object.__setattr__(self, 'tenant_id', str(UUID(self.tenant_id)))
            object.__setattr__(self, 'broker_registration_id', str(UUID(self.broker_registration_id)))
        except (TypeError, ValueError, AttributeError):
            raise ConnectorRejected('Invalid broker binding') from None
        if (not isinstance(self.employees, tuple) or not 1 <= len(self.employees) <= 5
                or any(not isinstance(e, ApprovedEmployee) for e in self.employees)
                or len({e.subject for e in self.employees}) != len(self.employees)
                or len({e.object_id for e in self.employees}) != len(self.employees)):
            raise ConnectorRejected('Invalid approved cohort')
        if not isinstance(self.verified_at, datetime) or self.verified_at.utcoffset() is None:
            raise ConnectorRejected('Invalid proof time')


def activate(connection, *, organization_id, workspace_id, request_id, verify, admin_subjects=(), enabled=False):
    """Verify externally, then atomically activate the exact approved request.

    ``verify`` is deployment-only: it must establish live tenant, application and
    collection authorization, consent and identity mapping. This module cannot
    determine that from an attestation. No default verifier or public route exists.
    """
    if enabled is not True or not callable(verify) or not admin_subjects:
        raise ConnectorRejected('Activation disabled')
    if not connection.autocommit or connection.info.transaction_status.name != 'IDLE':
        raise ConnectorRejected('Activation requires idle autocommit connection')
    scope = (organization_id, workspace_id, request_id)
    # Never call the broker for a missing, rejected or unapproved request.
    row = connection.execute('''SELECT r.collection_id,r.provider FROM connector_onboarding_requests r
        JOIN connector_admin_reviews d ON (d.organization_id,d.workspace_id,d.request_id)=
        (r.organization_id,r.workspace_id,r.id)
        WHERE (r.organization_id,r.workspace_id,r.id)=(%s,%s,%s) AND d.approved''', scope).fetchone()
    if not row:
        raise ConnectorRejected('Activation unavailable')
    collection_id, provider = row
    try:
        proof = verify(organization_id, workspace_id, request_id, collection_id)
    except Exception:
        raise ConnectorRejected('Broker verification unavailable') from None
    if not isinstance(proof, ActivationProof) or (
        proof.organization_id, proof.workspace_id, proof.request_id, proof.collection_id
    ) != (*scope, collection_id):
        raise ConnectorRejected('Broker binding mismatch')
    with connection.transaction(), connection.cursor() as cur:
        # Lock request and current membership/identity records; recheck after external verification.
        cur.execute('''SELECT r.requested_by,d.reviewed_by FROM connector_onboarding_requests r
            JOIN connector_admin_reviews d ON (d.organization_id,d.workspace_id,d.request_id)=
            (r.organization_id,r.workspace_id,r.id)
            JOIN workspace_memberships o ON (o.organization_id,o.workspace_id,o.principal_id)=
            (r.organization_id,r.workspace_id,r.requested_by)
            JOIN workspace_memberships a ON (a.organization_id,a.workspace_id,a.principal_id)=
            (r.organization_id,r.workspace_id,d.reviewed_by)
            JOIN principals op ON (op.organization_id,op.id)=(o.organization_id,o.principal_id)
            JOIN principals ap ON (ap.organization_id,ap.id)=(a.organization_id,a.principal_id)
            WHERE (r.organization_id,r.workspace_id,r.id)=(%s,%s,%s) AND r.collection_id=%s AND r.provider=%s
            AND d.approved AND r.requested_by<>d.reviewed_by AND o.active AND o.role='owner'
            AND a.active AND a.role IN ('owner','reviewer') AND op.active AND ap.active
            FOR UPDATE OF r FOR SHARE OF o,a,op,ap''', (*scope, collection_id, provider))
        actors = cur.fetchone()
        if not actors:
            raise ConnectorRejected('Activation unavailable')
        cur.execute('''SELECT principal_id,subject FROM identity_bindings WHERE organization_id=%s
            AND issuer=%s AND principal_id=ANY(%s) AND active FOR SHARE''',
            (organization_id, proof.identity_issuer, list(actors)))
        bindings = cur.fetchall()
        if not any(p == actors[0] for p, _ in bindings) or not any(
            p == actors[1] and subject in admin_subjects for p, subject in bindings
        ):
            raise ConnectorRejected('Current owner or administrator identity unavailable')
        cur.execute('SELECT clock_timestamp()')
        now = cur.fetchone()[0]
        if not now - timedelta(minutes=5) <= proof.verified_at.astimezone(timezone.utc) <= now:
            raise ConnectorRejected('Broker verification expired')
        cur.execute('''SELECT i.subject,i.principal_id FROM identity_bindings i
            JOIN principals p ON (p.organization_id,p.id)=(i.organization_id,i.principal_id)
            JOIN workspace_memberships m ON (m.organization_id,m.principal_id)=(p.organization_id,p.id)
            WHERE i.organization_id=%s AND m.workspace_id=%s AND i.issuer=%s AND i.subject=ANY(%s)
            AND i.active AND p.active AND m.active FOR SHARE OF i,p,m''',
            (organization_id, workspace_id, proof.identity_issuer, [e.subject for e in proof.employees]))
        mappings = cur.fetchall()
        if len(mappings) != len(proof.employees) or len({r[1] for r in mappings}) != len(mappings):
            raise ConnectorRejected('Approved employee mapping unavailable')
        registration = Registration(*scope,proof.broker_registration_id,collection_id,
                                    proof.tenant_id,proof.identity_issuer)
        if set(current_cohort(cur,registration)) != set(proof.employees):
            raise ConnectorRejected('Current consent proof mismatch')
        cur.execute('''SELECT a.connection_id,a.tenant_id::text,a.broker_registration_id::text,c.identity_issuer,c.status
            FROM connector_activations a JOIN connector_connections c
            ON (c.organization_id,c.id)=(a.organization_id,a.connection_id)
            WHERE (a.organization_id,a.workspace_id,a.request_id)=(%s,%s,%s) FOR SHARE OF c''', scope)
        existing = cur.fetchone()
        if existing:
            if existing[1:4] != (proof.tenant_id, proof.broker_registration_id, proof.identity_issuer) or existing[4] not in ('active','degraded'):
                raise ConnectorRejected('Existing activation unavailable')
            return existing[0]
        connector_id = str(uuid4())
        cur.execute('''INSERT INTO connector_connections
            (organization_id,id,workspace_id,provider,collection_id,identity_issuer,approved_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''',
            (organization_id, connector_id, workspace_id, provider, collection_id, proof.identity_issuer, actors[0]))
        cur.execute('INSERT INTO connector_schedules (organization_id,connection_id) VALUES (%s,%s)',
                    (organization_id, connector_id))
        cur.execute('''INSERT INTO connector_activations
            (organization_id,workspace_id,request_id,connection_id,provider,collection_id,tenant_id,broker_registration_id,verified_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (*scope, connector_id, provider, collection_id, proof.tenant_id, proof.broker_registration_id, proof.verified_at))
        return connector_id
