"""Explicit employee-consented MSAL flow, with no public callback or default vault.

The server must bind the expected employee to a verified workspace principal before
starting a flow. MSAL handles protocol validation and PKCE. The one-shot flow can
be exported to protected storage and resumed by the internal durable coordinator.
"""

from dataclasses import dataclass, field
import json
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit
from uuid import UUID

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_access import ApprovedEmployee
from ruleledger.ingestion.microsoft_access import DelegatedCredential
from ruleledger.persistence.microsoft_consent import Registration


SCOPES = ('https://graph.microsoft.com/Sites.Selected', 'https://graph.microsoft.com/User.Read')


def _sdk():
    import msal
    return msal.ConfidentialClientApplication, msal.SerializableTokenCache


@dataclass(slots=True)
class PendingConsent:
    registration: Registration
    employee: ApprovedEmployee
    authorization_url: str = field(repr=False)
    _flow: dict = field(repr=False)
    _client: object = field(repr=False)
    _cache: object = field(repr=False)
    _deadline: float = field(repr=False)
    _lock: Lock = field(default_factory=Lock, repr=False)
    _used: bool = field(default=False, repr=False)

    @property
    def state(self):
        return self._flow['state']


@dataclass(frozen=True,slots=True)
class RenewedCache:
    credential: DelegatedCredential = field(repr=False)
    changed_cache: str | None = field(default=None,repr=False)


class MicrosoftOAuth:
    def __init__(self, *, registration, client_id, credential_provider, redirect_uri,
                 store_cache, enabled=False, sdk_factory=_sdk, clock=monotonic):
        if enabled is not True or not isinstance(registration, Registration) or not all(
            callable(x) for x in (credential_provider,store_cache,sdk_factory,clock)
        ):
            raise ConnectorRejected('Microsoft OAuth disabled')
        try:
            self._client_id=str(UUID(client_id))
            parsed=urlsplit(redirect_uri)
            if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or not parsed.path:
                raise ValueError()
        except (ValueError,TypeError,AttributeError):
            raise ConnectorRejected('Invalid OAuth configuration') from None
        self._reg,self._provider,self._redirect,self._store=registration,credential_provider,redirect_uri,store_cache
        self._sdk,self._clock=sdk_factory,clock
        if registration.identity_issuer != f'https://login.microsoftonline.com/{registration.tenant_id}/v2.0':
            raise ConnectorRejected('OAuth issuer mismatch')

    @property
    def registration(self):
        return self._reg

    def _client_cache(self):
        client_type,cache_type=self._sdk()
        cache=cache_type()
        credential=self._provider()
        if not credential:
            raise ValueError()
        client=client_type(self._client_id,authority=f'https://login.microsoftonline.com/{self._reg.tenant_id}',
                           client_credential=credential,token_cache=cache)
        return client,cache

    def begin(self, employee):
        if not isinstance(employee, ApprovedEmployee):
            raise ConnectorRejected('Approved employee required')
        try:
            client,cache=self._client_cache()
            flow=client.initiate_auth_code_flow(list(SCOPES),redirect_uri=self._redirect)
            url=urlsplit(flow['auth_uri'])
            if (url.scheme,url.netloc,url.path)!=(
                'https','login.microsoftonline.com',f'/{self._reg.tenant_id}/oauth2/v2.0/authorize'
            ) or not isinstance(flow.get('state'),str) or not flow['state']:
                raise ValueError()
            return PendingConsent(self._reg,employee,flow['auth_uri'],flow,client,cache,self._clock()+600)
        except Exception:
            raise ConnectorRejected('Unable to start employee consent') from None

    def export_flow(self,pending):
        """Trusted caller must persist only via protected flow storage."""
        if not isinstance(pending,PendingConsent) or pending.registration!=self._reg:
            raise ConnectorRejected('Consent session unavailable')
        with pending._lock:
            if pending._used or self._clock()>=pending._deadline:
                raise ConnectorRejected('Consent session unavailable')
            pending._used=True
        return json.dumps({'client':self._client_id,'redirect':self._redirect,'flow':pending._flow})

    def resume(self,employee,serialized,response):
        """Only call after a durable session was atomically consumed by its owner."""
        try:
            data=json.loads(serialized)
            if data['client']!=self._client_id or data['redirect']!=self._redirect or not isinstance(employee,ApprovedEmployee):
                raise ValueError()
            flow=data['flow']
            if not isinstance(response,dict) or flow.get('state')!=response.get('state'):
                raise ValueError()
            client,cache=self._client_cache()
            pending=PendingConsent(self._reg,employee,flow['auth_uri'],flow,client,cache,self._clock()+60)
        except Exception:
            raise ConnectorRejected('Consent session unavailable') from None
        return self.complete(pending,response)

    def complete(self, pending, response):
        """Consume exactly once and store only after SDK-validated identity matches."""
        if not isinstance(pending,PendingConsent) or pending.registration!=self._reg:
            raise ConnectorRejected('Consent session unavailable')
        with pending._lock:
            if pending._used or self._clock()>=pending._deadline:
                raise ConnectorRejected('Consent session unavailable')
            pending._used=True
        if not isinstance(response,dict) or response.get('state')!=pending._flow.get('state') or not response.get('code') or response.get('error'):
            raise ConnectorRejected('Consent response unavailable')
        try:
            result=pending._client.acquire_token_by_auth_code_flow(pending._flow,response)
            claims=result.get('id_token_claims') or {}
            if (claims.get('tid'),claims.get('oid'),claims.get('iss'),claims.get('aud'))!=(
                self._reg.tenant_id,pending.employee.object_id,self._reg.identity_issuer,self._client_id
            ) or not result.get('access_token') or result.get('error'):
                raise ValueError()
            serialized=pending._cache.serialize()
            if not isinstance(serialized,str) or not 0<len(serialized.encode())<=60_000:
                raise ValueError()
            # The return value is an opaque vault reference, never cache/token material.
            return str(UUID(self._store(self._reg,pending.employee,serialized)))
        except Exception:
            raise ConnectorRejected('Employee consent verification unavailable') from None

    def renew(self,employee,serialized_cache):
        """Use MSAL's account-bound cache API; never parse or expose refresh material."""
        if not isinstance(employee,ApprovedEmployee) or not isinstance(serialized_cache,str) or not 0<len(serialized_cache.encode())<=60_000:
            raise ConnectorRejected('Credential renewal unavailable')
        try:
            client,cache=self._client_cache()
            cache.deserialize(serialized_cache)
            accounts=client.get_accounts()
            if len(accounts)!=1 or (accounts[0].get('realm'),accounts[0].get('local_account_id'))!=(self._reg.tenant_id,employee.object_id):
                raise ValueError()
            result=client.acquire_token_silent_with_error(list(SCOPES),account=accounts[0])
            token=result.get('access_token') if isinstance(result,dict) and not result.get('error') else None
            if not isinstance(token,str) or not token or len(token)>16384:
                raise ValueError()
            changed=cache.serialize() if cache.has_state_changed else None
            if changed is not None and (not isinstance(changed,str) or not 0<len(changed.encode())<=60_000):
                raise ValueError()
            return RenewedCache(DelegatedCredential(self._reg.tenant_id,employee.object_id,employee.subject,token),changed)
        except Exception:
            raise ConnectorRejected('Credential renewal unavailable; interactive consent may be required') from None
