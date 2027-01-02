"""Internal durable consent callback orchestration; no HTTP route is exposed."""

from hashlib import sha256
from datetime import timedelta
from uuid import uuid4

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_access import ApprovedEmployee
from ruleledger.persistence.actors import workspace_actor
from ruleledger.persistence.authorization import IdentityReference
from ruleledger.persistence.connectors import _idle
from ruleledger.persistence.microsoft_consent import Registration, ConsentReceipt, _lock_registration, record_consent, _uuid


def state_digest(value):
    if not isinstance(value,str) or not 1<=len(value)<=1024:
        raise ConnectorRejected('Consent session unavailable')
    return sha256(value.encode()).hexdigest()


def _principal(cur,reg,employee,identity):
    if not isinstance(identity,IdentityReference) or not isinstance(employee,ApprovedEmployee) or (
        identity.issuer,identity.subject
    )!=(reg.identity_issuer,employee.subject):
        raise ConnectorRejected('Consent identity unavailable')
    _lock_registration(cur,reg)
    return workspace_actor(cur,(reg.organization_id,reg.workspace_id),identity,('owner','reviewer','employee'))


def _start_budget(cur,reg,principal):
    # Request row is already locked by _principal; concurrent final inserts serialize.
    cur.execute('''SELECT count(*) FROM microsoft_consent_sessions WHERE organization_id=%s
        AND registration_id=%s AND principal_id=%s AND expires_at>clock_timestamp()''',
        (reg.organization_id,reg.registration_id,principal))
    if cur.fetchone()[0]>=3:
        raise ConnectorRejected('Consent start limit reached')


class ConsentSessions:
    """Trusted coordinator; authenticated employee and approved object mapping are server-owned."""
    def __init__(self,*,registration,oauth,vault,consent_seconds,enabled=False):
        if enabled is not True or not isinstance(registration,Registration) or getattr(oauth,'registration',None)!=registration or (
            type(consent_seconds) is not int or not 1<=consent_seconds<=86400
        ):
            raise ConnectorRejected('Consent sessions disabled')
        self._reg,self._oauth,self._vault,self._seconds=registration,oauth,vault,consent_seconds

    @property
    def registration(self):
        return self._reg

    def begin(self,connection,*,employee,identity):
        _idle(connection)
        reg=self._reg
        with connection.transaction(),connection.cursor() as cur:
            principal=_principal(cur,reg,employee,identity)
            _start_budget(cur,reg,principal)
            cur.execute('SELECT clock_timestamp()')
            expires=cur.fetchone()[0]+timedelta(minutes=10)
        pending=self._oauth.begin(employee)
        # SDK flow contains state/PKCE material; vault purpose is distinct from cache.
        digest=state_digest(pending.state)
        serialized=self._oauth.export_flow(pending)
        ref=_uuid(self._vault.store_flow(reg,employee,serialized))
        session_id=str(uuid4())
        with connection.transaction(),connection.cursor() as cur:
            if _principal(cur,reg,employee,identity)!=principal:
                raise ConnectorRejected('Consent identity changed')
            _start_budget(cur,reg,principal)
            cur.execute('''INSERT INTO microsoft_consent_sessions
                (organization_id,registration_id,session_id,subject,principal_id,object_id,state_digest,flow_ref,expires_at)
                SELECT %s,%s,%s,%s,%s,%s,%s,%s,%s WHERE %s>clock_timestamp() RETURNING session_id''',
                (reg.organization_id,reg.registration_id,session_id,employee.subject,principal,employee.object_id,digest,ref,expires,expires))
            if not cur.fetchone():
                raise ConnectorRejected('Consent session expired')
        return {'session_id':session_id,'authorization_url':pending.authorization_url}

    def complete(self,connection,*,session_id,identity,response,expected_employee=None):
        _idle(connection)
        reg=self._reg
        session_id=_uuid(session_id)
        if not isinstance(identity,IdentityReference) or identity.issuer!=reg.identity_issuer or not isinstance(response,dict):
            raise ConnectorRejected('Consent session unavailable')
        digest=state_digest(response.get('state'))
        with connection.transaction(),connection.cursor() as cur:
            _lock_registration(cur,reg)
            principal=workspace_actor(cur,(reg.organization_id,reg.workspace_id),identity,('owner','reviewer','employee'))
            cur.execute('''UPDATE microsoft_consent_sessions SET consumed_at=clock_timestamp()
                WHERE (organization_id,registration_id,session_id)=(%s,%s,%s)
                AND subject=%s AND principal_id=%s AND state_digest=%s AND consumed_at IS NULL AND expires_at>clock_timestamp()
                RETURNING object_id::text,flow_ref::text''',
                (reg.organization_id,reg.registration_id,session_id,identity.subject,principal,digest))
            row=cur.fetchone()
            if not row:
                raise ConnectorRejected('Consent session unavailable')
        # Consumed before any remote action: failure requires a new interactive consent flow.
        employee=ApprovedEmployee(identity.subject,row[0])
        if expected_employee is not None and employee!=expected_employee:
            raise ConnectorRejected('Consent identity changed')
        serialized=self._vault.load_flow(reg,employee,row[1])
        ref=self._oauth.resume(employee,serialized,response)
        with connection.transaction(),connection.cursor() as cur:
            if _principal(cur,reg,employee,identity)!=principal:
                raise ConnectorRejected('Consent identity changed')
            cur.execute('SELECT clock_timestamp()')
            expires=cur.fetchone()[0]+timedelta(seconds=self._seconds)
            record_consent(connection,ConsentReceipt(reg,employee,ref,expires),enabled=True)
        return {'status':'consent_recorded'}
