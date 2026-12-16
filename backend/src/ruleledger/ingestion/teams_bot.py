"""Bot Framework transport for the Teams bot: verify inbound activities, send replies.

Inbound: every activity must carry a Bot Connector JWT signed with a key published by
`login.botframework.com`, issued by `https://api.botframework.com`, for our bot's app ID, with a
`serviceUrl` claim equal to the activity's, and a signing key endorsed for the activity's channel
(Microsoft: "Authentication with the Bot Connector API"). Keys are fetched from the fixed metadata
URL, cached, refreshed at least every 24 hours and on an unknown key ID at most every 5 minutes.
This is the one place Ruleledger discovers keys over the network; the employee API keeps pinned keys.

Outbound: replies go only to allow-listed Bot Connector hosts, with a client-credentials token
for `https://api.botframework.com/.default` from the bot's single-tenant Entra app.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from threading import Lock
from time import monotonic
from urllib.parse import quote, urlsplit

import jwt

from ruleledger.ingestion.microsoft_transport import HttpResult, https_request

OPENID_METADATA = 'https://login.botframework.com/v1/.well-known/openidconfiguration'
KEY_HOST = 'login.botframework.com'
ISSUER = 'https://api.botframework.com'
CLOCK_SKEW_SECONDS = 300
KEYS_MAX_AGE = 24 * 3600
UNKNOWN_KEY_REFRESH = 300


class BotAuthDenied(ValueError):
    def __init__(self, status: int):
        super().__init__('Bot authentication failed')
        self.status = status


class BotSendFailed(RuntimeError):
    pass


@dataclass(frozen=True)
class SigningKey:
    key: object
    endorsements: frozenset[str]


def _json(result: HttpResult) -> dict:
    if not isinstance(result, HttpResult) or result.status != 200:
        raise BotAuthDenied(503)
    try:
        value = json.loads(result.body)
    except (ValueError, UnicodeError):
        raise BotAuthDenied(503) from None
    if not isinstance(value, dict):
        raise BotAuthDenied(503)
    return value


class BotFrameworkKeys:
    def __init__(self, *, request=https_request, clock=monotonic):
        self._request, self._clock, self._lock = request, clock, Lock()
        self._keys: dict[str, SigningKey] = {}
        self._fetched = None

    def _fetch(self):
        meta = _json(self._request('GET', OPENID_METADATA, headers={'Accept': 'application/json'}, max_bytes=65536))
        uri = meta.get('jwks_uri')
        p = urlsplit(uri) if isinstance(uri, str) else None
        if p is None or p.scheme != 'https' or p.hostname != KEY_HOST or p.port is not None or p.username:
            raise BotAuthDenied(503)
        data = _json(self._request('GET', uri, headers={'Accept': 'application/json'}, max_bytes=262144))
        keys = {}
        for item in data.get('keys') or []:
            if not isinstance(item, dict) or item.get('kty') != 'RSA' or not isinstance(item.get('kid'), str):
                continue
            try:
                key = jwt.PyJWK(item, algorithm='RS256').key
            except (jwt.PyJWKError, ValueError, TypeError):
                continue
            endorsements = item.get('endorsements') or []
            keys[item['kid']] = SigningKey(key, frozenset(e for e in endorsements if isinstance(e, str)))
        if not keys:
            raise BotAuthDenied(503)
        self._keys, self._fetched = keys, self._clock()

    def get(self, kid: str) -> SigningKey | None:
        with self._lock:
            now = self._clock()
            stale = self._fetched is None or now - self._fetched > KEYS_MAX_AGE
            unknown = kid not in self._keys and (self._fetched is None or now - self._fetched > UNKNOWN_KEY_REFRESH)
            if stale or unknown:
                self._fetch()
            return self._keys.get(kid)


class BotTokenVerifier:
    def __init__(self, *, app_id: str, keys, channel: str = 'msteams'):
        if not isinstance(app_id, str) or not app_id.strip():
            raise ValueError('Bot app ID required')
        self._app_id, self._keys, self._channel = app_id, keys, channel

    def verify(self, authorization: str | None, activity: dict) -> dict:
        if not isinstance(authorization, str) or not authorization.startswith('Bearer ') or len(authorization) > 16384:
            raise BotAuthDenied(401)
        token = authorization[7:].strip()
        try:
            header = jwt.get_unverified_header(token)
        except jwt.InvalidTokenError:
            raise BotAuthDenied(401) from None
        if header.get('alg') != 'RS256' or not isinstance(header.get('kid'), str):
            raise BotAuthDenied(401)
        signing = self._keys.get(header['kid'])
        if signing is None:
            raise BotAuthDenied(401)
        try:
            claims = jwt.decode(token, signing.key, algorithms=['RS256'], audience=self._app_id, issuer=ISSUER,
                                leeway=CLOCK_SKEW_SECONDS, options={'require': ['exp', 'iss', 'aud']})
        except jwt.InvalidTokenError:
            raise BotAuthDenied(401) from None
        if activity.get('channelId') != self._channel:
            raise BotAuthDenied(403)
        if self._channel not in signing.endorsements:
            raise BotAuthDenied(403)  # the key is not endorsed for this channel
        if claims.get('serviceurl') != activity.get('serviceUrl'):
            raise BotAuthDenied(401)
        return claims


class BotConnectorClient:
    """Sends activities to a conversation through the Bot Connector service."""

    def __init__(self, *, token_source, allowed_hosts: tuple[str, ...], request=https_request):
        if not allowed_hosts:
            raise ValueError('Allowed Bot Connector hosts required')
        self._token_source, self._hosts, self._request = token_source, allowed_hosts, request

    def send(self, service_url: str, conversation_id: str, activity: dict, *, reply_to_id: str | None = None):
        from ruleledger.persistence.teams import check_service_url
        base = check_service_url(service_url, self._hosts)
        path = f'v3/conversations/{quote(conversation_id, safe="")}/activities'
        if reply_to_id:
            path += '/' + quote(reply_to_id, safe='')
        body = json.dumps(activity, ensure_ascii=False).encode('utf-8')
        if len(body) > 28_000:
            raise BotSendFailed('Activity too large')
        token = self._token_source.token()
        try:
            result = self._request('POST', base + path, headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json; charset=utf-8',
                                                                   'Accept': 'application/json'}, body=body, max_bytes=65536)
        except Exception:
            raise BotSendFailed('Bot Connector unavailable') from None
        if not isinstance(result, HttpResult) or result.status not in (200, 201, 202):
            raise BotSendFailed('Bot Connector refused the activity')


    def get_json(self, service_url: str, path: str) -> dict:
        """A read from the Bot Connector service (meeting details), same hosts and token as sending."""
        from ruleledger.persistence.teams import check_service_url
        base = check_service_url(service_url, self._hosts)
        if not isinstance(path, str) or not path.startswith('v1/meetings/') or '..' in path or len(path) > 1000:
            raise BotSendFailed('Bot Connector path refused')
        try:
            result = self._request('GET', base + path, headers={'Authorization': 'Bearer ' + self._token_source.token(), 'Accept': 'application/json'},
                                   body=None, max_bytes=65536)
        except Exception:
            raise BotSendFailed('Bot Connector unavailable') from None
        if not isinstance(result, HttpResult) or result.status != 200:
            raise BotSendFailed('Bot Connector refused the request')
        return _json(result)


def bot_client(*, app_id: str, tenant_id: str, secret_provider, allowed_hosts: tuple[str, ...], request=https_request) -> BotConnectorClient:
    """The bot's outbound client: single-tenant Entra app credentials, Bot Framework scope. No network until first send."""
    from ruleledger.ingestion.microsoft_transport import EntraApplicationToken
    tokens = EntraApplicationToken(tenant_id=tenant_id, client_id=app_id, secret_provider=secret_provider, enabled=True, request=request,
                                   scope='https://api.botframework.com/.default')
    return BotConnectorClient(token_source=tokens, allowed_hosts=allowed_hosts, request=request)
