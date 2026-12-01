"""Leased SDK cache renewal with immutable vault rotation and consent fencing."""

from uuid import uuid4

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_access import ApprovedEmployee, DelegatedCredential
from ruleledger.ingestion.microsoft_oauth import RenewedCache
from ruleledger.persistence.connectors import _idle
from ruleledger.persistence.microsoft_consent import Registration, current_consent, _lock_registration, _uuid


class RenewingConsentBroker:
    """Trusted internal DelegatedBroker for one explicit registration; disabled by default."""
    def __init__(self,*,registration,connection_factory,oauth,vault,enabled=False):
        if enabled is not True or not isinstance(registration,Registration) or not callable(connection_factory) or getattr(oauth,'registration',None)!=registration:
            raise ConnectorRejected('Credential renewal disabled')
        self._reg,self._connect,self._oauth,self._vault=registration,connection_factory,oauth,vault

    def _claim(self,employee,lease):
        reg=self._reg
        with self._connect() as conn:
            _idle(conn)
            with conn.transaction(),conn.cursor() as cur:
                _lock_registration(cur,reg)
                row=current_consent(conn,reg,employee)
                if not row:
                    return None
                cur.execute('''UPDATE microsoft_employee_consents SET renewal_token=%s,renewal_until=clock_timestamp()+interval '2 minutes'
                    WHERE organization_id=%s AND registration_id=%s AND subject=%s AND generation=%s
                    AND revoked_at IS NULL AND expires_at>clock_timestamp()
                    AND (renewal_token IS NULL OR renewal_until<=clock_timestamp()) RETURNING subject''',
                    (lease,reg.organization_id,reg.registration_id,employee.subject,row[1]))
                return row if cur.fetchone() else None

    def _finish(self,employee,lease,row,new_ref):
        reg=self._reg
        with self._connect() as conn:
            _idle(conn)
            with conn.transaction(),conn.cursor() as cur:
                _lock_registration(cur,reg)
                if current_consent(conn,reg,employee)!=row:
                    return False
                cur.execute('''UPDATE microsoft_employee_consents SET credential_ref=%s,
                    generation=generation+CASE WHEN credential_ref<>%s::uuid THEN 1 ELSE 0 END,
                    renewal_token=NULL,renewal_until=NULL
                    WHERE organization_id=%s AND registration_id=%s AND subject=%s AND generation=%s
                    AND renewal_token=%s AND renewal_until>clock_timestamp() AND revoked_at IS NULL
                    AND expires_at>clock_timestamp() RETURNING generation''',
                    (new_ref,new_ref,reg.organization_id,reg.registration_id,employee.subject,row[1],lease))
                updated=cur.fetchone()
                if not updated:
                    return False
            # Recheck current consent outside transaction before handing credential to the resolver.
            return current_consent(conn,reg,employee)==(new_ref,updated[0])

    def _release(self,employee,lease):
        reg=self._reg
        with self._connect() as conn:
            _idle(conn)
            conn.execute('''UPDATE microsoft_employee_consents SET renewal_token=NULL,renewal_until=NULL
                WHERE organization_id=%s AND registration_id=%s AND subject=%s AND renewal_token=%s''',
                (reg.organization_id,reg.registration_id,employee.subject,lease))

    def credential(self,employee):
        if not isinstance(employee,ApprovedEmployee):
            return None
        lease=str(uuid4())
        try:
            row=self._claim(employee,lease)
            if not row:
                return None
            try:
                cached=self._vault.load(self._reg,employee,row[0])
                result=self._oauth.renew(employee,cached)
                if not isinstance(result,RenewedCache) or not isinstance(result.credential,DelegatedCredential) or (
                    result.credential.tenant_id,result.credential.object_id,result.credential.subject
                )!=(self._reg.tenant_id,employee.object_id,employee.subject):
                    return None
                ref=row[0] if result.changed_cache is None else _uuid(self._vault.store(self._reg,employee,result.changed_cache))
                return result.credential if self._finish(employee,lease,row,ref) else None
            finally:
                self._release(employee,lease)
        except Exception:
            return None
