"""Slack channel connector (M13): threads as chat transcripts, channel members as the people who may read them.

One connection is one channel of one Slack workspace (`T…!!C…`). A resource is one thread (its root message's
`ts`); its snapshot is every message in the thread, serialized in the chat-transcript shape the existing parser
reads (`{"messages": [{id, timestamp, author, text, replyToId}]}`). Who may read it is the channel's current
membership, as Slack user IDs, which an administrator maps to people (`identity_bindings`, issuer
`urn:ruleledger:slack:<team>`); someone not mapped never gets access.

Files shared in the channel (M26) are resources of their own (`file:F…`): PDFs, Office files, CSV and images
(read with OCR), downloaded with the bot token from files.slack.com only. A file is read only while it is still
shared in this channel, and the channel's members are its audience, like the threads that mention it. Threads note
the file by name.

The bot token belongs to a Slack app the customer installs with read-only scopes: channels:history,
groups:history, channels:read, groups:read, users:read, files:read. It never posts. Only slack.com and
files.slack.com are contacted.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from urllib.parse import urlencode

from ruleledger.ingestion.connector_contract import AccessRevoked, ChangePage, ConnectorRejected, ConnectorThrottled, ResourceSnapshot

PROVIDER = 'slack-channel'
API = 'https://slack.com/api/'
METHODS = frozenset({'conversations.history', 'conversations.replies', 'conversations.members', 'conversations.info', 'users.info', 'auth.test',
                     'files.info'})
FILE_TYPES = frozenset({'application/pdf', 'text/csv', 'image/png', 'image/jpeg', 'image/tiff',
                        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        'application/vnd.openxmlformats-officedocument.presentationml.presentation'})
MAX_FILES_PER_PAGE = 20
MAX_RESPONSE = 4_000_000
MAX_THREAD = 1000
MAX_MEMBERS = 1000
PAGE = 50
_GONE = frozenset({'channel_not_found', 'not_in_channel', 'is_archived', 'access_denied', 'missing_scope', 'account_inactive',
                   'token_revoked', 'invalid_auth', 'not_authed', 'team_access_not_granted'})


def team_id(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'[TE][A-Z0-9]{2,20}', value):
        raise ConnectorRejected('Invalid Slack workspace identifier')
    return value


def channel_id(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'[CG][A-Z0-9]{2,20}', value):
        raise ConnectorRejected('Invalid Slack channel identifier')
    return value


def ts(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{9,11}\.[0-9]{6}', value):
        raise ConnectorRejected('Invalid Slack message timestamp')
    return value


def user_id(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'[UW][A-Z0-9]{2,20}', value):
        raise ConnectorRejected('Invalid Slack user identifier')
    return value


def file_id(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'F[A-Z0-9]{2,20}', value):
        raise ConnectorRejected('Invalid Slack file identifier')
    return value


def slack_issuer(team: str) -> str:
    return f'urn:ruleledger:slack:{team_id(team)}'


def parse_collection(collection_id: str) -> dict:
    if not isinstance(collection_id, str) or collection_id.count('!!') != 1:
        raise ConnectorRejected('Invalid Slack collection')
    team, channel = collection_id.split('!!')
    return dict(team=team_id(team), channel=channel_id(channel))


class SlackClient:
    """Bot-token Web API client: only slack.com, only the read methods above, bounded responses, no redirects."""

    def __init__(self, *, token_provider, request=None, enabled=False):
        if enabled is not True or not callable(token_provider):
            raise ConnectorRejected('Slack access is not configured')
        if request is None:
            from ruleledger.ingestion.microsoft_transport import https_request as request
        self._token, self._request = token_provider, request

    def call(self, method: str, **params) -> dict:
        if method not in METHODS:
            raise ConnectorRejected('Slack method not allowed')
        token = self._token()
        if not isinstance(token, str) or not token.startswith('xoxb-') or len(token) > 512:
            raise ConnectorRejected('Slack bot token unavailable')
        query = urlencode({k: v for k, v in params.items() if v is not None})
        try:
            result = self._request('GET', f'{API}{method}' + (f'?{query}' if query else ''),
                                   headers={'Authorization': f'Bearer {token}', 'Accept': 'application/json'}, max_bytes=MAX_RESPONSE)
        except ConnectorRejected:
            raise
        except Exception as exc:
            status = getattr(exc, 'status', None)
            if status == 429:
                raise ConnectorThrottled(getattr(exc, 'retry_after', None)) from None
            raise ConnectorRejected('Slack request unavailable') from None
        if result.status == 429:
            raise ConnectorThrottled(result.retry_after)
        if result.status != 200:
            raise ConnectorRejected('Slack request unavailable')
        try:
            data = json.loads(result.body)
        except (ValueError, UnicodeError):
            raise ConnectorRejected('Invalid Slack response') from None
        if not isinstance(data, dict):
            raise ConnectorRejected('Invalid Slack response')
        if data.get('ok') is not True:
            error = data.get('error')
            if error == 'ratelimited':
                raise ConnectorThrottled(None)
            if error in _GONE:
                raise AccessRevoked(error)
            if error in ('thread_not_found', 'file_not_found', 'file_deleted'):
                raise LookupError(error)
            raise ConnectorRejected('Slack request refused')
        return data


    def download(self, url: str) -> bytes:
        """A shared file's private download: files.slack.com only, bot token, bounded, no redirects."""
        from urllib.parse import urlsplit
        from ruleledger.ingestion.blocks import MAX_PAYLOAD
        p = urlsplit(url) if isinstance(url, str) else None
        if p is None or p.scheme != 'https' or p.hostname != 'files.slack.com' or p.port is not None or p.username \
                or not p.path.startswith('/files-pri/') or '..' in p.path:
            raise ConnectorRejected('Slack file URL outside files.slack.com')
        token = self._token()
        if not isinstance(token, str) or not token.startswith('xoxb-') or len(token) > 512:
            raise ConnectorRejected('Slack bot token unavailable')
        try:
            result = self._request('GET', url, headers={'Authorization': f'Bearer {token}'}, max_bytes=MAX_PAYLOAD)
        except ConnectorRejected:
            raise
        except Exception:
            raise ConnectorRejected('Slack file unavailable') from None
        if result.status == 429:
            raise ConnectorThrottled(result.retry_after)
        if result.status in (401, 403, 404):
            raise AccessRevoked('file')
        if result.status != 200 or not result.body or len(result.body) > MAX_PAYLOAD:
            raise ConnectorRejected('Slack file unavailable')
        return result.body


def _iso(value: str) -> str:
    return datetime.fromtimestamp(float(value), tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _cursor(value) -> str | None:
    """Slack's own pagination cursor: opaque base64-ish; bounded and printable."""
    if value in (None, ''):
        return None
    if not isinstance(value, str) or len(value) > 512 or not re.fullmatch(r'[A-Za-z0-9=_+/:-]+', value):
        raise ConnectorRejected('Invalid Slack pagination cursor')
    return value


class SlackChannelAdapter:
    provider = PROVIDER

    def __init__(self, *, team, channel, client=None):
        self.team, self.channel = team_id(team), channel_id(channel)
        self.collection_id = f'{self.team}!!{self.channel}'
        self.identity_issuer = slack_issuer(self.team)
        self._client = client
        self._names: dict[str, str] = {}
        self._thread_files: list[str] = []  # files seen in threads read during this page, replies included

    # --- what people see: names, not IDs
    def _name(self, user):
        if not isinstance(user, str):
            return None
        if user not in self._names:
            try:
                profile = self._client.call('users.info', user=user_id(user)).get('user') or {}
            except (ConnectorRejected, AccessRevoked, LookupError):
                profile = {}
            name = (profile.get('profile') or {}).get('real_name') or profile.get('real_name') or profile.get('name') or user
            self._names[user] = re.sub(r'[\x00-\x1f]', ' ', str(name))[:120]
        return self._names[user]

    def _text(self, text) -> str:
        text = text if isinstance(text, str) else ''
        text = re.sub(r'<@([UW][A-Z0-9]{2,20})(?:\|[^>]*)?>', lambda m: '@' + (self._name(m.group(1)) or 'someone'), text)
        text = re.sub(r'<#[CG][A-Z0-9]{2,20}\|([^>]*)>', r'#\1', text)
        text = re.sub(r'<!(here|channel|everyone)[^>]*>', r'@\1', text)
        text = re.sub(r'<(https?://[^>|]+)\|([^>]+)>', r'\2 (\1)', text)
        text = re.sub(r'<(https?://[^>]+)>', r'\1', text)
        return text.replace('&lt;', '<').replace('&gt;', '>').replace('&amp;', '&')

    def _members(self) -> tuple[str, ...]:
        members, cursor = [], None
        for _ in range(MAX_MEMBERS // 200 + 1):
            page = self._client.call('conversations.members', channel=self.channel, limit=200, cursor=cursor)
            members += [user_id(m) for m in page.get('members') or []]
            cursor = _cursor((page.get('response_metadata') or {}).get('next_cursor'))
            if cursor is None:
                break
        if not members or len(members) > MAX_MEMBERS:
            raise ConnectorRejected('Slack channel membership unavailable')
        return tuple(dict.fromkeys(members))

    def _thread(self, root: str) -> ResourceSnapshot:
        messages, cursor = [], None
        try:
            while True:
                page = self._client.call('conversations.replies', channel=self.channel, ts=ts(root), limit=200, cursor=cursor)
                messages += [m for m in page.get('messages') or [] if isinstance(m, dict)]
                cursor = _cursor((page.get('response_metadata') or {}).get('next_cursor'))
                if cursor is None or len(messages) >= MAX_THREAD:
                    break
        except LookupError:
            return ResourceSnapshot(root, 'deleted')
        items = []
        for m in messages[:MAX_THREAD]:
            if m.get('subtype') in ('channel_join', 'channel_leave', 'bot_message', 'tombstone') or not isinstance(m.get('ts'), str):
                continue
            text = self._text(m.get('text'))
            self._thread_files += [f.get('id') for f in m.get('files') or [] if isinstance(f, dict) and isinstance(f.get('id'), str)]
            names = [f.get('name') for f in m.get('files') or [] if isinstance(f, dict) and isinstance(f.get('name'), str)]
            if names:
                text = (text + '\n' if text.strip() else '') + '; '.join(f'[shared file: {re.sub(r"[\x00-\x1f]", " ", n)[:200]}]' for n in names[:10])
            if not text.strip():
                continue
            item = dict(id=ts(m['ts']), timestamp=_iso(m['ts']), author=self._name(m.get('user')), text=text)
            if m.get('thread_ts') and m['thread_ts'] != m['ts']:
                item['replyToId'] = ts(m['thread_ts'])
            items.append(item)
        if not items:
            return ResourceSnapshot(root, 'deleted')
        payload = json.dumps({'messages': items}, ensure_ascii=False, sort_keys=True).encode()
        revision = 'slack-' + sha256(payload).hexdigest()[:32]
        return ResourceSnapshot(root, 'active', revision, 'application/json', payload, self._members())

    def fetch_page(self, cursor: str | None) -> ChangePage:
        """New and edited threads since the last pass. The cursor is the newest thread time seen ("ts:<ts>") or,
        mid-way through a pass, that plus Slack's page cursor ("ts:<ts>;page:<cursor>;upto:<newest>")."""
        oldest, page_cursor, upto = '0', None, None
        if cursor:
            parts = dict(p.split(':', 1) for p in cursor.split(';') if ':' in p)
            oldest = ts(parts['ts']) if parts.get('ts') not in (None, '0') else '0'
            page_cursor, upto = _cursor(parts.get('page')), parts.get('upto')
        try:
            page = self._client.call('conversations.history', channel=self.channel, oldest=None if oldest == '0' else oldest,
                                     limit=PAGE, cursor=page_cursor, inclusive='false')
        except AccessRevoked:
            raise
        roots, newest = [], upto or oldest
        for m in page.get('messages') or []:
            if not isinstance(m, dict) or not isinstance(m.get('ts'), str) or m.get('subtype') in ('channel_join', 'channel_leave'):
                continue
            root = ts(m['ts'])
            roots.append(root)
            if float(root) > float(newest):
                newest = root
        self._thread_files = []
        threads = tuple(self._thread(r) for r in dict.fromkeys(roots))
        resources = threads + tuple(self._file(f) for f in list(dict.fromkeys(self._thread_files))[:MAX_FILES_PER_PAGE])
        following = _cursor((page.get('response_metadata') or {}).get('next_cursor')) if page.get('has_more') else None
        next_cursor = f'ts:{oldest};page:{following};upto:{newest}' if following else f'ts:{newest}'
        return ChangePage(next_cursor, resources)

    def _file(self, fid: str) -> ResourceSnapshot:
        """One shared file, while it is still shared in this channel and of a type the parsers read."""
        resource = f'file:{file_id(fid)}'
        try:
            info = self._client.call('files.info', file=fid).get('file') or {}
        except LookupError:
            return ResourceSnapshot(resource, 'deleted')
        except AccessRevoked as exc:
            return ResourceSnapshot(resource, 'deleted' if str(exc) in ('file_not_found', 'file_deleted') else 'access_revoked')
        shares = info.get('shares') if isinstance(info.get('shares'), dict) else {}
        shared_here = any(isinstance(where, dict) and self.channel in where for where in shares.values()) \
            or self.channel in (info.get('channels') or []) or self.channel in (info.get('groups') or [])
        media, size = info.get('mimetype'), info.get('size')
        if info.get('id') != fid or not shared_here or info.get('is_external') or media not in FILE_TYPES:
            return ResourceSnapshot(resource, 'deleted')
        from ruleledger.ingestion.blocks import MAX_PAYLOAD
        if type(size) is not int or not 0 < size <= MAX_PAYLOAD:
            return ResourceSnapshot(resource, 'deleted')
        try:
            payload = self._client.download(info.get('url_private_download'))
        except AccessRevoked:
            return ResourceSnapshot(resource, 'access_revoked')
        revision = 'slack-file-' + sha256(payload).hexdigest()[:32]
        return ResourceSnapshot(resource, 'active', revision, media, payload, self._members())

    def refresh_resource(self, resource_id: str) -> ResourceSnapshot:
        """A known thread or file again (new replies, edits, unsharing, membership changes)."""
        try:
            if resource_id.startswith('file:'):
                return self._file(resource_id[5:])
            return self._thread(ts(resource_id))
        except AccessRevoked:
            return ResourceSnapshot(resource_id, 'access_revoked')

    def verify(self) -> dict:
        """Activation check: the token is for this workspace and the app can read this channel."""
        who = self._client.call('auth.test')
        if who.get('team_id') != self.team:
            raise ConnectorRejected('Slack token is for another workspace')
        info = self._client.call('conversations.info', channel=self.channel).get('channel') or {}
        if info.get('id') != self.channel or info.get('is_archived'):
            raise ConnectorRejected('Slack channel unavailable')
        return dict(team=self.team, channel=self.channel, members=len(self._members()), private=bool(info.get('is_private')))
