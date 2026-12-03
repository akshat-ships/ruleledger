"""Microsoft Entra ID access tokens for the Ruleledger API (one tenant).

Accepts only v2.0 user tokens issued by the configured tenant for this API: RS256 signed with a key
from `login.microsoftonline.com/<tenant>/discovery/v2.0/keys`, issuer `.../<tenant>/v2.0`, audience the
API's client ID, `tid` the tenant, and the configured delegated scope in `scp` (app-only tokens carry
`roles`, not `scp`, and are refused). The person is identified by `oid`, the object ID that is the same
for every application in the tenant, so the web app, the Teams bot and SCIM provisioning all name the
same person. Keys are cached, refreshed at least daily and on an unknown key ID at most every 5 minutes.
"""

from __future__ import annotations

import json
from threading import Lock
from time import monotonic
from uuid import UUID

import jwt

from ruleledger.api.authentication import AuthenticationDenied
from ruleledger.persistence.authorization import IdentityReference

LOGIN_HOST = 'login.microsoftonline.com'
CLOCK_SKEW_SECONDS = 120
KEYS_MAX_AGE = 24 * 3600
UNKNOWN_KEY_REFRESH = 300


def entra_issuer(tenant_id: str) -> str:
    return f'https://{LOGIN_HOST}/{UUID(tenant_id)}/v2.0'


class TenantKeys:
    """Signing keys for one Entra tenant, fetched from Microsoft's fixed JWKS URL."""

    def __init__(self, tenant_id: str, *, request=None, clock=monotonic):
        from ruleledger.ingestion.microsoft_transport import https_request
        self._url = f'https://{LOGIN_HOST}/{UUID(tenant_id)}/discovery/v2.0/keys'
        self._request, self._clock, self._lock = request or https_request, clock, Lock()
        self._keys: dict[str, object] = {}
        self._fetched = None

    def _fetch(self):
        try:
            result = self._request('GET', self._url, headers={'Accept': 'application/json'}, max_bytes=262144)
            data = json.loads(result.body) if result.status == 200 else None
        except Exception:
            data = None
        if not isinstance(data, dict):
            raise AuthenticationDenied('Signing keys unavailable')
        keys = {}
        for item in data.get('keys') or []:
            if isinstance(item, dict) and item.get('kty') == 'RSA' and isinstance(item.get('kid'), str) and item.get('use', 'sig') == 'sig':
                try:
                    keys[item['kid']] = jwt.PyJWK(item, algorithm='RS256').key
                except (jwt.PyJWKError, ValueError, TypeError):
                    continue
        if not keys:
            raise AuthenticationDenied('Signing keys unavailable')
        self._keys, self._fetched = keys, self._clock()

    def get(self, kid: str):
        with self._lock:
            now = self._clock()
            stale = self._fetched is None or now - self._fetched > KEYS_MAX_AGE
            unknown = kid not in self._keys and (self._fetched is None or now - self._fetched > UNKNOWN_KEY_REFRESH)
            if stale or unknown:
                self._fetch()
            return self._keys.get(kid)


class EntraTokenVerifier:
    def __init__(self, settings, *, keys=None):
        self._tenant = str(UUID(settings.entra_tenant_id))
        self._issuer = entra_issuer(self._tenant)
        self._audience, self._scope = settings.audience, settings.entra_scope
        self._keys = keys or TenantKeys(self._tenant)

    def verify(self, token: str) -> IdentityReference:
        if not isinstance(token, str) or not token or len(token) > 16384:
            raise AuthenticationDenied('Invalid access token')
        try:
            header = jwt.get_unverified_header(token)
            if header.get('alg') != 'RS256' or not isinstance(header.get('kid'), str):
                raise AuthenticationDenied('Invalid access token')
            key = self._keys.get(header['kid'])
            if key is None:
                raise AuthenticationDenied('Invalid access token')
            claims = jwt.decode(token, key, algorithms=['RS256'], audience=self._audience, issuer=self._issuer, leeway=CLOCK_SKEW_SECONDS,
                                options={'require': ['exp', 'iat', 'iss', 'aud', 'oid', 'tid']})
            if claims.get('ver') != '2.0' or claims.get('tid') != self._tenant:
                raise AuthenticationDenied('Invalid access token')
            scopes = claims.get('scp')
            if not isinstance(scopes, str) or self._scope not in scopes.split(' '):
                raise AuthenticationDenied('Invalid access token')  # app-only tokens have no scp
            return IdentityReference(self._issuer, str(UUID(claims['oid'])))
        except AuthenticationDenied:
            raise
        except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError) as exc:
            raise AuthenticationDenied('Invalid access token') from exc
