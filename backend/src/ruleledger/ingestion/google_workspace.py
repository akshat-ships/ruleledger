"""Google Workspace connectors (M25, ADR-103): a shared drive and one Gmail label of a shared mailbox account.

Everything is read with the deployment's service account. Who may read what comes in is the current membership of
one Google group, named by an organization administrator:

- Shared drive: a file is granted only when its own permission list includes that group (Drive lists the shared
  drive's member permissions on every file in it). A file without the group, for example one in a limited-access
  folder, is withheld. The group itself must be a member of the shared drive, checked at activation.
- Gmail label: the service account reads the mailbox through domain-wide delegation, limited to Gmail read-only.
  Google does not expose who has delegated access to a mailbox, so the readers group rests on the administrator's
  recorded statement, as for Exchange shared mailboxes (ADR-102).

Group members are read through the Admin SDK Directory API, impersonating a Workspace administrator with only the
group-membership read-only scope. Members map to people only through identity bindings to their Google account ID
(the `sub` of Google sign-in), never by email. Content is fetched with no redirects from Google's API hosts only.

Not verified against a real Workspace domain. Unknown or unexpected shapes fail closed.
"""

from __future__ import annotations

import base64
import json
import re
from threading import Lock
from time import monotonic, time
from urllib.parse import quote, urlencode, urlsplit

from ruleledger.ingestion.blocks import MAX_PAYLOAD
from ruleledger.domain.sender_domains import allowed as senders_allowed, domain_of as sender_domain_of, normalize as normalize_senders
from ruleledger.ingestion.connector_contract import AccessRevoked, ChangePage, ConnectorRejected, ConnectorThrottled, ResourceSnapshot
from ruleledger.ingestion.microsoft_transport import HttpResult, https_request

GOOGLE_ISSUER = 'https://accounts.google.com'
DRIVE_PROVIDER, GMAIL_PROVIDER = 'google-drive', 'gmail-label'
PROVIDERS = (DRIVE_PROVIDER, GMAIL_PROVIDER)
HOSTS = frozenset({'www.googleapis.com', 'gmail.googleapis.com', 'admin.googleapis.com'})
TOKEN_URL = 'https://oauth2.googleapis.com/token'
DRIVE = 'https://www.googleapis.com/drive/v3'
GMAIL = 'https://gmail.googleapis.com/gmail/v1/users/me'
DIRECTORY = 'https://admin.googleapis.com/admin/directory/v1'
SCOPE_DRIVE = 'https://www.googleapis.com/auth/drive.readonly'
SCOPE_GMAIL = 'https://www.googleapis.com/auth/gmail.readonly'
SCOPE_MEMBERS = 'https://www.googleapis.com/auth/admin.directory.group.member.readonly'
SCOPES = (SCOPE_DRIVE, SCOPE_GMAIL, SCOPE_MEMBERS)
MAX_JSON = 2_000_000
MAX_MEMBERS = 1000
MEMBERSHIP_TTL = 300.0
EXPORTS = {  # Google-native files are exported to formats the parsers read
    'application/vnd.google-apps.document': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'application/vnd.google-apps.spreadsheet': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.google-apps.presentation': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
}
_EMAIL = re.compile(r'^[A-Za-z0-9._%+-]{1,64}@([A-Za-z0-9-]{1,63}\.)+[A-Za-z]{2,24}$')
_DRIVE_ID = re.compile(r'^[A-Za-z0-9_-]{10,100}$')
_FILE_ID = re.compile(r'^[A-Za-z0-9_-]{10,200}$')
_LABEL = re.compile(r'^(INBOX|Label_[0-9]{1,20})$')
_MESSAGE = re.compile(r'^[0-9a-f]{8,32}$')
_ACCOUNT = re.compile(r'^[0-9]{5,30}$')


class GoogleError(RuntimeError):
    def __init__(self, status, retry_after=None):
        super().__init__(f'Google API {status}')
        self.status, self.retry_after = status, retry_after


def email(value) -> str:
    if not isinstance(value, str) or not _EMAIL.fullmatch(value.strip()):
        raise ConnectorRejected('Invalid email address')
    return value.strip().lower()


def domain_of(address: str) -> str:
    return email(address).split('@', 1)[1]


def drive_id(value) -> str:
    if not isinstance(value, str) or not _DRIVE_ID.fullmatch(value):
        raise ConnectorRejected('Invalid shared drive ID')
    return value


def account_id(value) -> str:
    """A Google account ID: the `sub` of Google sign-in and the Directory user ID."""
    if not isinstance(value, str) or not _ACCOUNT.fullmatch(value):
        raise ConnectorRejected('Invalid Google account ID')
    return value


def gmail_collection(mailbox, label) -> str:
    """`<local>!<domain>!!<label>`: collection IDs allow only letters, digits and `_ ! . -`."""
    if not isinstance(label, str) or not _LABEL.fullmatch(label):
        raise ConnectorRejected('Invalid Gmail label ID')
    local, domain = email(mailbox).split('@', 1)
    if not re.fullmatch(r'[a-z0-9._-]+', local):
        raise ConnectorRejected('Use a mailbox address with only letters, digits, dots, dashes and underscores')
    return f'{local}!{domain}!!{label}'


def parse_collection(provider, collection_id) -> dict:
    if provider == DRIVE_PROVIDER:
        return dict(drive=drive_id(collection_id))
    if provider == GMAIL_PROVIDER and isinstance(collection_id, str) and collection_id.count('!!') == 1:
        address, label = collection_id.split('!!')
        if address.count('!') == 1:
            mailbox = address.replace('!', '@')
            if gmail_collection(mailbox, label) == collection_id:
                return dict(mailbox=mailbox, label=label)
    raise ConnectorRejected('Invalid Google collection identifier')


# --- Authentication ------------------------------------------------------------------------------------------------

class ServiceAccountToken:
    """OAuth 2.0 JWT bearer flow for one service account, scope and (optionally) impersonated Workspace user."""

    def __init__(self, *, key_info: dict, scope: str, subject: str | None = None, enabled=False, request=https_request, clock=time):
        if enabled is not True or scope not in SCOPES:
            raise ConnectorRejected('Google authentication disabled')
        if not isinstance(key_info, dict) or key_info.get('type') != 'service_account':
            raise ConnectorRejected('Invalid service account key')
        self.client_email = email(key_info.get('client_email'))
        self._key, self._key_id = key_info.get('private_key'), key_info.get('private_key_id')
        if not isinstance(self._key, str) or 'PRIVATE KEY' not in self._key:
            raise ConnectorRejected('Invalid service account key')
        self.scope, self.subject = scope, (email(subject) if subject is not None else None)
        self._request, self._clock, self._lock = request, clock, Lock()
        self._token, self._expiry = None, 0.0

    def token(self) -> str:
        import jwt
        with self._lock:
            now = self._clock()
            if self._token is not None and now < self._expiry:
                return self._token
            claims = dict(iss=self.client_email, scope=self.scope, aud=TOKEN_URL, iat=int(now), exp=int(now) + 3600)
            if self.subject:
                claims['sub'] = self.subject
            try:
                assertion = jwt.encode(claims, self._key, algorithm='RS256', headers={'kid': self._key_id} if self._key_id else None)
            except Exception:
                raise ConnectorRejected('Service account key unusable') from None
            body = urlencode({'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer', 'assertion': assertion}).encode('ascii')
            try:
                result = self._request('POST', TOKEN_URL, headers={'Content-Type': 'application/x-www-form-urlencoded'}, body=body, max_bytes=65536)
            except Exception:
                raise ConnectorRejected('Google token endpoint unavailable') from None
            if not isinstance(result, HttpResult) or result.status != 200:
                raise AccessRevoked('Google refused the service account (delegation or scope not granted?)')
            try:
                data = json.loads(result.body)
                token, lifetime = data['access_token'], int(data.get('expires_in', 0))
            except (ValueError, KeyError, TypeError):
                raise ConnectorRejected('Malformed Google token response') from None
            if not isinstance(token, str) or not 0 < len(token) <= 4096 or lifetime < 120:
                raise ConnectorRejected('Malformed Google token response')
            self._token, self._expiry = token, now + min(lifetime, 3600) - 60
            return token


class GoogleReader:
    """GET only, Google API hosts only, under fixed path prefixes; no redirects."""

    def __init__(self, *, token_source, prefixes, request=https_request):
        urls = [urlsplit(p) for p in prefixes]
        if not urls or any(u.scheme != 'https' or u.hostname not in HOSTS or u.query for u in urls):
            raise ConnectorRejected('Invalid Google reader scope')
        self._token, self._prefixes, self._request = token_source, tuple((u.hostname, u.path) for u in urls), request

    def _check(self, url):
        p = urlsplit(url)
        if p.scheme != 'https' or p.port is not None or p.username or p.fragment or \
                not any(p.hostname == host and (p.path == path or p.path.startswith(path.rstrip('/') + '/')) for host, path in self._prefixes):
            raise ConnectorRejected('Google URL outside connection scope')

    def get(self, url, *, max_bytes=MAX_JSON) -> bytes:
        self._check(url)
        try:
            result = self._request('GET', url, headers={'Authorization': 'Bearer ' + self._token.token(), 'Accept': '*/*'}, max_bytes=max_bytes)
        except (ConnectorRejected, AccessRevoked):
            raise
        except Exception:
            raise ConnectorRejected('Google request unavailable') from None
        if not isinstance(result, HttpResult) or len(result.body) > max_bytes:
            raise ConnectorRejected('Invalid Google response')
        if result.status == 429:
            raise ConnectorThrottled(result.retry_after)
        if result.status != 200:
            raise GoogleError(result.status, result.retry_after)
        return result.body

    def get_json(self, url) -> dict:
        body = self.get(url)  # throttling and refusals propagate as they are
        try:
            data = json.loads(body)
        except ValueError:
            raise ConnectorRejected('Malformed Google response') from None
        if not isinstance(data, dict):
            raise ConnectorRejected('Malformed Google response')
        return data


# --- Group membership ----------------------------------------------------------------------------------------------

class GoogleGroupMembers:
    """Active user members (including through nested groups) of one Google group, by Google account ID."""

    def __init__(self, *, group, token_source, request=https_request, clock=monotonic, ttl=MEMBERSHIP_TTL):
        if getattr(token_source, 'scope', None) != SCOPE_MEMBERS or not getattr(token_source, 'subject', None):
            raise ConnectorRejected('Group membership needs a delegated directory token')
        self.group = email(group)
        self._base = f'{DIRECTORY}/groups/{quote(self.group, safe="@.")}'
        self._reader = GoogleReader(token_source=token_source, prefixes=(self._base,), request=request)
        self._clock, self._ttl, self._cached = clock, ttl, None

    def describe(self) -> dict:
        try:
            data = self._reader.get_json(self._base)
        except GoogleError:
            raise ConnectorRejected('The readers group cannot be read (domain-wide delegation for group members granted?)') from None
        if str(data.get('email', '')).lower() != self.group or not isinstance(data.get('name'), str):
            raise ConnectorRejected('Malformed group')
        return dict(name=data['name'][:256] or self.group, email=self.group)

    def members(self) -> tuple[str, ...]:
        now = self._clock()
        if self._cached is not None and now - self._cached[0] < self._ttl:
            return self._cached[1]
        found, token = set(), None
        for _ in range(20):
            query = {'includeDerivedMembership': 'true', 'maxResults': '200'}
            if token:
                query['pageToken'] = token
            try:
                page = self._reader.get_json(f'{self._base}/members?{urlencode(query)}')
            except GoogleError as exc:
                if exc.status in (401, 403, 404):
                    raise AccessRevoked('Group membership unavailable') from None
                raise ConnectorRejected('Group members unavailable') from None
            members = page.get('members', [])
            if not isinstance(members, list):
                raise ConnectorRejected('Malformed group members page')
            for m in members:
                if isinstance(m, dict) and m.get('type') == 'USER' and m.get('status', 'ACTIVE') == 'ACTIVE':
                    try:
                        found.add(account_id(m.get('id')))
                    except ConnectorRejected:
                        continue
                if len(found) > MAX_MEMBERS:
                    raise ConnectorRejected('Group too large for one connection')
            token = page.get('nextPageToken')
            if not token:
                result = tuple(sorted(found))
                self._cached = (now, result)
                return result
            if not isinstance(token, str) or len(token) > 2048:
                raise ConnectorRejected('Malformed group members page')
        raise ConnectorRejected('Too many member pages')


def _grant(members: GoogleGroupMembers):
    try:
        return members.members() or None
    except AccessRevoked:
        return None


def _throttled_or(exc: GoogleError):
    if exc.status == 403 and exc.retry_after is not None:
        raise ConnectorThrottled(exc.retry_after) from None


# --- Shared drive --------------------------------------------------------------------------------------------------

class SharedDriveAdapter:
    provider = DRIVE_PROVIDER
    identity_issuer = GOOGLE_ISSUER

    def __init__(self, *, drive, reader: GoogleReader | None, members: GoogleGroupMembers | None):
        self.drive = drive_id(drive)
        self.collection_id = self.drive
        self.prefixes = (f'{DRIVE}/files', f'{DRIVE}/changes', f'{DRIVE}/drives/{self.drive}')
        self._reader, self._members = reader, members

    def _q(self, **extra):
        return urlencode({'supportsAllDrives': 'true', **extra})

    def drive_info(self) -> dict:
        data = self._reader.get_json(f'{DRIVE}/drives/{self.drive}?{self._q(fields="id,name")}')
        if data.get('id') != self.drive:
            raise ConnectorRejected('Shared drive unavailable')
        return data

    def group_is_member(self) -> bool:
        return self._has_group(self.drive)

    def _has_group(self, file_id) -> bool:
        url = f'{DRIVE}/files/{file_id}/permissions?{self._q(fields="permissions(type,emailAddress,role,deleted),nextPageToken", pageSize="100")}'
        try:
            data = self._reader.get_json(url)
        except GoogleError as exc:
            _throttled_or(exc)
            return False
        perms = data.get('permissions')
        if not isinstance(perms, list) or data.get('nextPageToken'):
            return False  # unknown or longer than one page: withhold
        return any(isinstance(p, dict) and p.get('type') == 'group' and str(p.get('emailAddress', '')).lower() == self._members.group
                   and p.get('role') in ('reader', 'commenter', 'writer', 'fileOrganizer', 'organizer') and not p.get('deleted')
                   for p in perms)

    def _snapshot(self, file_id) -> ResourceSnapshot:
        if not _FILE_ID.fullmatch(file_id):
            raise ConnectorRejected('Invalid Drive file ID')
        try:
            meta = self._reader.get_json(f'{DRIVE}/files/{file_id}?{self._q(fields="id,mimeType,version,size,trashed,driveId")}')
        except GoogleError as exc:
            _throttled_or(exc)
            if exc.status == 404:
                return ResourceSnapshot(file_id, 'deleted')
            if exc.status in (401, 403):
                return ResourceSnapshot(file_id, 'access_revoked')
            raise ConnectorRejected('Drive file unavailable') from None
        if meta.get('id') != file_id or meta.get('driveId') != self.drive or meta.get('trashed') is True:
            return ResourceSnapshot(file_id, 'deleted')
        media, version = meta.get('mimeType'), meta.get('version')
        if not isinstance(media, str) or not isinstance(version, str) or not version.isdecimal():
            raise ConnectorRejected('Malformed Drive file')
        if media == 'application/vnd.google-apps.folder' or (media.startswith('application/vnd.google-apps.') and media not in EXPORTS):
            return ResourceSnapshot(file_id, 'deleted')  # folders, forms, shortcuts: nothing to read
        if not self._has_group(file_id):
            return ResourceSnapshot(file_id, 'access_revoked')
        subjects = _grant(self._members)
        if subjects is None:
            return ResourceSnapshot(file_id, 'access_revoked')
        if media in EXPORTS:
            media = EXPORTS[media]
            url = f'{DRIVE}/files/{file_id}/export?{urlencode({"mimeType": media})}'
        else:
            size = meta.get('size')
            if not isinstance(size, str) or not size.isdecimal() or not 0 < int(size) <= MAX_PAYLOAD:
                return ResourceSnapshot(file_id, 'deleted')  # empty or too large to read
            url = f'{DRIVE}/files/{file_id}?{self._q(alt="media")}'
        try:
            payload = self._reader.get(url, max_bytes=MAX_PAYLOAD)
        except GoogleError as exc:
            _throttled_or(exc)
            return ResourceSnapshot(file_id, 'access_revoked' if exc.status in (401, 403) else 'deleted')
        if not payload:
            return ResourceSnapshot(file_id, 'deleted')
        return ResourceSnapshot(file_id, 'active', f'v{version}', media, payload, subjects)

    def _sender_listed(self, message_id) -> bool:
        """The From header only (Gmail's metadata format), read before the raw message."""
        data = self._reader.get_json(f'{GMAIL}/messages/{message_id}?' + urlencode({'format': 'metadata', 'metadataHeaders': 'From'}))
        if not isinstance(data, dict) or data.get('id') != message_id:
            raise ConnectorRejected('Gmail message identity mismatch')
        headers = (data.get('payload') or {}).get('headers') or []
        values = [h.get('value') for h in headers if isinstance(h, dict) and str(h.get('name', '')).lower() == 'from']
        return len(values) == 1 and senders_allowed(sender_domain_of(values[0]), self._senders)

    def refresh_resource(self, resource_id) -> ResourceSnapshot:
        return self._snapshot(resource_id)

    def fetch_page(self, cursor) -> ChangePage:
        """First a full listing (`list:<startToken>:<pageToken>`), then the change feed (`changes:<pageToken>`)."""
        if cursor is None:
            start = self._reader.get_json(f'{DRIVE}/changes/startPageToken?{self._q(driveId=self.drive)}').get('startPageToken')
            cursor = f'list:{_token(start)}:'
        kind, _, rest = cursor.partition(':')
        if kind == 'list':
            start, _, page_token = rest.partition(':')
            query = dict(corpora='drive', driveId=self.drive, includeItemsFromAllDrives='true', pageSize='25', q='trashed=false',
                         fields='files(id),nextPageToken')
            if page_token:
                query['pageToken'] = page_token
            data = self._reader.get_json(f'{DRIVE}/files?{self._q(**query)}')
            files = [f.get('id') for f in data.get('files', []) if isinstance(f, dict)]
            nxt = data.get('nextPageToken')
            return ChangePage(f'list:{start}:{_token(nxt)}' if nxt else f'changes:{_token(start)}',
                              tuple(self._snapshot(f) for f in dict.fromkeys(files)))
        if kind != 'changes':
            raise ConnectorRejected('Invalid Drive cursor')
        query = dict(pageToken=_token(rest), driveId=self.drive, includeItemsFromAllDrives='true', pageSize='25',
                     fields='changes(fileId,removed),nextPageToken,newStartPageToken')
        data = self._reader.get_json(f'{DRIVE}/changes?{self._q(**query)}')
        ids = [c.get('fileId') for c in data.get('changes', []) if isinstance(c, dict) and isinstance(c.get('fileId'), str)]
        nxt = data.get('nextPageToken') or data.get('newStartPageToken')
        return ChangePage(f'changes:{_token(nxt)}', tuple(self._snapshot(f) for f in dict.fromkeys(ids)))


def _token(value) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= 2048 or ':' in value:
        raise ConnectorRejected('Malformed Google page token')
    return value


# --- Gmail label ---------------------------------------------------------------------------------------------------

class GmailLabelAdapter:
    provider = GMAIL_PROVIDER
    identity_issuer = GOOGLE_ISSUER

    def __init__(self, *, mailbox, label, reader: GoogleReader | None, members: GoogleGroupMembers | None, sender_domains=()):
        self.collection_id = gmail_collection(mailbox, label)
        self.mailbox, self.label = email(mailbox), label
        self._senders = normalize_senders(sender_domains)  # empty: every sender (ADR-115)
        self.prefixes = (GMAIL,)
        self._reader, self._members = reader, members

    def label_info(self) -> dict:
        data = self._reader.get_json(f'{GMAIL}/labels/{self.label}')
        if data.get('id') != self.label:
            raise ConnectorRejected('Gmail label unavailable')
        return data

    def _snapshot(self, message_id) -> ResourceSnapshot:
        if not _MESSAGE.fullmatch(message_id):
            raise ConnectorRejected('Invalid Gmail message ID')
        try:
            if self._senders and not self._sender_listed(message_id):
                return ResourceSnapshot(message_id, 'deleted')  # outside the owner's sender filter: never downloaded
            data = self._reader.get_json(f'{GMAIL}/messages/{message_id}?format=raw')
        except GoogleError as exc:
            _throttled_or(exc)
            if exc.status == 404:
                return ResourceSnapshot(message_id, 'deleted')
            if exc.status in (401, 403):
                return ResourceSnapshot(message_id, 'access_revoked')
            raise ConnectorRejected('Gmail message unavailable') from None
        labels = data.get('labelIds') or []
        if data.get('id') != message_id or not isinstance(labels, list) or self.label not in labels or 'TRASH' in labels or 'SPAM' in labels:
            return ResourceSnapshot(message_id, 'deleted')
        raw = data.get('raw')
        try:
            payload = base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4)) if isinstance(raw, str) else b''
        except ValueError:
            raise ConnectorRejected('Malformed Gmail message') from None
        if not 0 < len(payload) <= MAX_PAYLOAD:
            return ResourceSnapshot(message_id, 'deleted')
        subjects = _grant(self._members)
        if subjects is None:
            return ResourceSnapshot(message_id, 'access_revoked')
        return ResourceSnapshot(message_id, 'active', message_id, 'message/rfc822', payload, subjects)

    def _sender_listed(self, message_id) -> bool:
        """The From header only (Gmail's metadata format), read before the raw message."""
        data = self._reader.get_json(f'{GMAIL}/messages/{message_id}?' + urlencode({'format': 'metadata', 'metadataHeaders': 'From'}))
        if not isinstance(data, dict) or data.get('id') != message_id:
            raise ConnectorRejected('Gmail message identity mismatch')
        headers = (data.get('payload') or {}).get('headers') or []
        values = [h.get('value') for h in headers if isinstance(h, dict) and str(h.get('name', '')).lower() == 'from']
        return len(values) == 1 and senders_allowed(sender_domain_of(values[0]), self._senders)

    def refresh_resource(self, resource_id) -> ResourceSnapshot:
        return self._snapshot(resource_id)

    def fetch_page(self, cursor) -> ChangePage:
        """First the label's messages (`list:<historyId>:<pageToken>`), then history since then (`history:<historyId>`)."""
        if cursor is None:
            cursor = f'list:{_history(self._reader.get_json(f"{GMAIL}/profile").get("historyId"))}:'
        kind, _, rest = cursor.partition(':')
        if kind == 'list':
            start, _, page_token = rest.partition(':')
            query = {'labelIds': self.label, 'maxResults': '25'}
            if page_token:
                query['pageToken'] = page_token
            data = self._reader.get_json(f'{GMAIL}/messages?{urlencode(query)}')
            ids = [m.get('id') for m in data.get('messages', []) if isinstance(m, dict) and isinstance(m.get('id'), str)]
            nxt = data.get('nextPageToken')
            return ChangePage(f'list:{start}:{_token(nxt)}' if nxt else f'history:{start}', tuple(self._snapshot(i) for i in dict.fromkeys(ids)))
        if kind != 'history':
            raise ConnectorRejected('Invalid Gmail cursor')
        start, _, page_token = rest.partition(':')
        query = [('startHistoryId', _history(start)), ('labelId', self.label), ('maxResults', '50')] + \
            [('historyTypes', t) for t in ('messageAdded', 'messageDeleted', 'labelAdded', 'labelRemoved')]
        if page_token:
            query.append(('pageToken', page_token))
        try:
            data = self._reader.get_json(f'{GMAIL}/history?{urlencode(query)}')
        except GoogleError as exc:
            _throttled_or(exc)
            if exc.status == 404:  # history too old: list the label again from now
                return ChangePage(f'list:{_history(self._reader.get_json(f"{GMAIL}/profile").get("historyId"))}:', ())
            raise ConnectorRejected('Gmail history unavailable') from None
        ids = []
        for h in data.get('history', []):
            for key in ('messagesAdded', 'messagesDeleted', 'labelsAdded', 'labelsRemoved'):
                for change in (h.get(key) or []) if isinstance(h, dict) else []:
                    mid = (change.get('message') or {}).get('id') if isinstance(change, dict) else None
                    if isinstance(mid, str):
                        ids.append(mid)
        ids = list(dict.fromkeys(ids))[:50]
        nxt = data.get('nextPageToken')
        latest = _history(data.get('historyId', start))
        return ChangePage(f'history:{start}:{_token(nxt)}' if nxt else f'history:{latest}', tuple(self._snapshot(i) for i in ids))


def _history(value) -> str:
    value = str(value) if type(value) in (int, str) else ''
    if not value.isdecimal() or len(value) > 30:
        raise ConnectorRejected('Malformed Gmail history ID')
    return value


# --- Assembly ------------------------------------------------------------------------------------------------------

def google_adapter(provider, collection_id, *, key_info, admin_subject, group, request=https_request, clock=monotonic, sender_domains=()):
    """The adapter for one collection; a separate least-scope token for content and for membership."""
    args = parse_collection(provider, collection_id)
    members = GoogleGroupMembers(group=group, token_source=ServiceAccountToken(key_info=key_info, scope=SCOPE_MEMBERS, subject=admin_subject,
                                                                               enabled=True, request=request), request=request, clock=clock)
    if provider == DRIVE_PROVIDER:
        adapter = SharedDriveAdapter(drive=args['drive'], reader=None, members=members)
        token = ServiceAccountToken(key_info=key_info, scope=SCOPE_DRIVE, enabled=True, request=request)  # the drive lists the account
    else:
        adapter = GmailLabelAdapter(**args, reader=None, members=members, sender_domains=sender_domains)
        token = ServiceAccountToken(key_info=key_info, scope=SCOPE_GMAIL, subject=args['mailbox'], enabled=True, request=request)
    adapter._reader = GoogleReader(token_source=token, prefixes=adapter.prefixes, request=request)
    adapter.group_members = members
    return adapter


def verify(adapter) -> dict:
    """Activation checks: the group exists and has members, the collection is readable, and (drive) the group is a member."""
    group = adapter.group_members.describe()
    people = adapter.group_members.members()
    if not people:
        raise ConnectorRejected('The readers group has no members')
    try:
        if adapter.provider == DRIVE_PROVIDER:
            name = adapter.drive_info().get('name', '')
            if not adapter.group_is_member():
                raise ConnectorRejected('The readers group is not a member of this shared drive')
        else:
            name = adapter.label_info().get('name', '')
    except GoogleError as exc:
        raise ConnectorRejected(f'The service account cannot read this collection (Google said {exc.status})') from None
    adapter.fetch_page(None)
    return dict(group_name=group['name'], members=len(people), collection_name=str(name)[:200])
