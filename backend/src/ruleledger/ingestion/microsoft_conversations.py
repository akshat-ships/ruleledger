"""Read-only Microsoft Graph adapters for Teams channel threads, meeting transcripts and a shared mailbox.

Same contract as the drive adapter (`microsoft_drive.py`): authoritative current-state snapshots,
continuations confined to the selected collection, content re-checked after download, and
grants only from an independent effective-access proof, never from Graph sharing data.

- Teams channel: one resource per thread (root post + replies), as a chat export the parser reads.
  Delta returns root posts only and covers about eight months; a new reply is picked up when the
  thread is refreshed, so the scheduler's refresh of known resources is required, not optional.
- Meeting transcripts: one resource per transcript (WebVTT) of meetings organized by one user.
  Microsoft offers no delegated access to transcripts, so access is granted only to the organizer
  when the organizer is an approved, consenting employee (conservative; attendees need a separate proof).
- Shared mailbox: one resource per message in one folder, as MIME (message/rfc822), so triage
  sees the authentication headers.

Microsoft does not document every continuation shape (for example the transcript delta link), so
continuations are accepted only on the selected resource's own path, exactly as returned.
"""

from __future__ import annotations

from hashlib import sha256
import json
import re
from typing import Protocol
from urllib.parse import quote, urlsplit
from uuid import UUID

from ruleledger.ingestion.blocks import MAX_PAYLOAD
from ruleledger.domain.sender_domains import allowed as senders_allowed, domain_of as sender_domain_of, normalize as normalize_senders
from ruleledger.ingestion.connector_contract import AccessRevoked, ChangePage, ConnectorRejected, ConnectorThrottled, ResourceSnapshot, identifier
from ruleledger.ingestion.microsoft_drive import CursorExpired, GraphError

GRAPH = 'https://graph.microsoft.com'
MAX_PER_PAGE = 5  # snapshots per page: bounded by the connector page payload limit
MAX_REPLY_PAGES = 20


_ESCAPES = {':': '!c', '@': '!a', '=': '!e', '+': '!p'}


def encode_part(value: str) -> str:
    """Reversible encoding into the onboarding identifier alphabet ([A-Za-z0-9_!.-]); '!' never occurs in Graph IDs."""
    return ''.join(_ESCAPES.get(ch, ch) for ch in value)


def decode_part(value: str) -> str:
    out, i = [], 0
    reverse = {v: k for k, v in _ESCAPES.items()}
    while i < len(value):
        if value[i] == '!':
            if value[i:i + 2] not in reverse:
                raise ConnectorRejected('Invalid collection identifier')
            out.append(reverse[value[i:i + 2]])
            i += 2
        else:
            out.append(value[i])
            i += 1
    return ''.join(out)


def guid(value) -> str:
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise ConnectorRejected('Invalid Microsoft identifier') from None


def channel_id(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'19:[A-Za-z0-9_.-]{1,300}@thread\.[a-z0-9]{1,20}', value):
        raise ConnectorRejected('Invalid Teams channel identifier')
    return value


def message_id(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,32}', value):
        raise ConnectorRejected('Invalid Teams message identifier')
    return value


def opaque_id(value) -> str:
    """Mail, meeting and transcript IDs: base64-like, never path separators."""
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9=_+-]{1,1024}', value):
        raise ConnectorRejected('Unsupported Graph identifier')
    return value


class ScopedReader(Protocol):
    """Trusted transport restricted to the adapter's own Graph paths (see ScopedGraphReader)."""
    def get_json(self, url: str, *, page_size: int | None = None) -> dict: ...
    def download(self, url: str, *, max_bytes: int, accept: str) -> bytes: ...


class ConversationAccess(Protocol):
    """Independent proof of who may read one resource; None when unknown. Never inferred from names."""
    def subjects(self, *, url: str, matches) -> tuple[str, ...] | None: ...


def _throttle_or(exc: GraphError, otherwise):
    if exc.status == 429 or (exc.status == 503 and exc.retry_after is not None):
        raise ConnectorThrottled(exc.retry_after) from None
    if exc.status == 410:
        raise CursorExpired('Controlled resynchronization required') from None
    return otherwise


def _checked_subjects(subjects):
    if subjects is None or subjects == ():
        return None
    if not isinstance(subjects, tuple) or len(subjects) > 1000 or len(set(subjects)) != len(subjects):
        raise ConnectorRejected('Invalid effective access proof')
    for subject in subjects:
        identifier(subject)
    return subjects


class _DeltaAdapter:
    provider = ''
    collection_id = ''
    _delta_prefix = ''  # continuation paths must start with this

    def __init__(self, reader: ScopedReader, access: ConversationAccess | None):
        self._reader, self._access = reader, access
        self.identity_issuer = getattr(access, 'identity_issuer', None)

    def _first(self) -> str:
        raise NotImplementedError

    def _cursor(self, url):
        if not isinstance(url, str) or len(url) > 8192 or any(ord(c) < 33 or ord(c) == 127 for c in url):
            raise ConnectorRejected('Invalid Graph continuation')
        p = urlsplit(url)
        if p.scheme != 'https' or p.netloc != 'graph.microsoft.com' or not p.path.startswith(self._delta_prefix) or p.fragment:
            raise ConnectorRejected('Graph continuation outside selected collection')
        return url

    def fetch_page(self, cursor):
        url = self._first() if cursor is None else self._cursor(cursor)
        try:
            page = self._reader.get_json(url, page_size=MAX_PER_PAGE)
        except GraphError as exc:
            _throttle_or(exc, None)
            if exc.status in (401, 403):
                raise AccessRevoked('Collection access unavailable') from None
            raise ConnectorRejected('Graph delta unavailable') from None
        if not isinstance(page, dict) or not isinstance(page.get('value'), list) or len(page['value']) > MAX_PER_PAGE:
            raise ConnectorRejected('Malformed or oversized Graph page')
        links = [page[k] for k in ('@odata.nextLink', '@odata.deltaLink') if k in page]
        if len(links) != 1:
            raise ConnectorRejected('Missing or ambiguous continuation')
        resources, seen = [], set()
        for item in page['value']:
            if not isinstance(item, dict):
                raise ConnectorRejected('Invalid Graph item')
            resource_id = self._resource_id(item)
            if resource_id in seen:  # Graph may repeat items after a token reset
                continue
            seen.add(resource_id)
            removed = '@removed' in item or bool(item.get('deletedDateTime'))
            snapshot = ResourceSnapshot(resource_id, 'deleted') if removed else self._guarded(resource_id, item)
            if snapshot is not None:
                resources.append(snapshot)
        return ChangePage(self._cursor(links[0]), tuple(resources))

    def refresh_resource(self, resource_id):
        """Recheck a known resource (new replies, revoked access) even if delta reports nothing."""
        return self._guarded(self._parse_resource_id(resource_id), {}) or ResourceSnapshot(resource_id, 'access_revoked')

    def _guarded(self, resource_id, hint):
        try:
            return self._snapshot(resource_id, hint)
        except GraphError as exc:
            _throttle_or(exc, None)
            if exc.status == 401:
                raise AccessRevoked('Collection authentication unavailable') from None
            if exc.status == 404:
                return ResourceSnapshot(resource_id, 'deleted')
            if exc.status == 403:
                return ResourceSnapshot(resource_id, 'access_revoked')
            raise ConnectorRejected('Graph resource unavailable') from None

    def _grant(self, resource_id, url, matches, revision, media_type, payload):
        if self._access is None:
            return ResourceSnapshot(resource_id, 'access_revoked')
        subjects = _checked_subjects(self._access.subjects(url=url, matches=matches))
        if subjects is None:
            return ResourceSnapshot(resource_id, 'access_revoked')
        if _checked_subjects(self._access.subjects(url=url, matches=matches)) != subjects:  # reconcile once more
            return ResourceSnapshot(resource_id, 'access_revoked')
        return ResourceSnapshot(resource_id, 'active', revision, media_type, payload, subjects)


def _minimal(message):
    """Only what the chat parser needs; no reactions, mentions, attachments or hosted content."""
    sender = (message.get('from') or {}).get('user') or {}
    body = message.get('body') or {}
    out = {'id': message.get('id'), 'createdDateTime': message.get('createdDateTime'),
           'from': {'user': {'displayName': sender.get('displayName')}},
           'body': {'contentType': body.get('contentType'), 'content': body.get('content')}}
    if message.get('replyToId'):
        out['replyToId'] = message['replyToId']
    return out


class TeamsChannelAdapter(_DeltaAdapter):
    provider = 'microsoft-teams-channel'

    def __init__(self, *, team_id, channel, reader, access=None):
        super().__init__(reader, access)
        self._team, self._channel = guid(team_id), channel_id(channel)
        self.collection_id = f'{self._team}!!{encode_part(self._channel)}'
        self._base = f'{GRAPH}/v1.0/teams/{self._team}/channels/{quote(self._channel, safe=":@")}/messages'
        self._delta_prefix = urlsplit(self._base + '/delta').path
        self.graph_prefixes = (urlsplit(self._base).path,)

    def _first(self):
        return self._base + f'/delta?$top={MAX_PER_PAGE}'

    def _resource_id(self, item):
        return message_id(item.get('id'))

    _parse_resource_id = staticmethod(message_id)

    def _root(self, root_id):
        data = self._reader.get_json(f'{self._base}/{root_id}')
        if not isinstance(data, dict) or data.get('id') != root_id or data.get('replyToId'):
            raise ConnectorRejected('Teams message identity mismatch')
        return data

    def _replies(self, root_id):
        path = urlsplit(f'{self._base}/{root_id}/replies').path
        url, out = f'{self._base}/{root_id}/replies?$top=50', []
        for _ in range(MAX_REPLY_PAGES):
            page = self._reader.get_json(url)
            if not isinstance(page, dict) or not isinstance(page.get('value'), list):
                raise ConnectorRejected('Malformed replies page')
            out += [m for m in page['value'] if isinstance(m, dict) and m.get('replyToId') == root_id]
            url = page.get('@odata.nextLink')
            if url is None:
                return out
            p = urlsplit(url) if isinstance(url, str) else None
            if p is None or (p.scheme, p.netloc, p.path) != ('https', 'graph.microsoft.com', path):
                raise ConnectorRejected('Replies continuation outside thread')
        return None  # too long a thread to take whole

    def _snapshot(self, root_id, hint):
        root = self._root(root_id)
        if root.get('deletedDateTime'):
            return ResourceSnapshot(root_id, 'deleted')
        if root.get('messageType') != 'message':
            return None  # system events are not evidence
        replies = self._replies(root_id)
        if replies is None:
            return None
        again = self._root(root_id)
        if any(again.get(k) != root.get(k) for k in ('etag', 'lastModifiedDateTime')):
            raise ConnectorRejected('Teams thread changed during fetch')
        thread = [root] + [r for r in replies if not r.get('deletedDateTime') and r.get('messageType') == 'message']
        payload = json.dumps({'value': [_minimal(m) for m in thread]}, ensure_ascii=False, sort_keys=True).encode()
        if len(payload) > MAX_PAYLOAD:
            return None  # oversized threads are not taken partially
        revision = sha256(payload).hexdigest()
        return self._grant(root_id, f'{self._base}/{root_id}', lambda d: d.get('id') == root_id and not d.get('deletedDateTime'),
                           revision, 'application/json', payload)


class MeetingTranscriptAdapter(_DeltaAdapter):
    provider = 'microsoft-teams-transcripts'

    def __init__(self, *, organizer_id, reader, access=None):
        super().__init__(reader, access)
        self._organizer = guid(organizer_id)
        self.collection_id = self._organizer
        self._users = f'{GRAPH}/v1.0/users/{self._organizer}/onlineMeetings'
        self._delta_prefix = urlsplit(f'{self._users}/getAllTranscripts').path
        self.graph_prefixes = (urlsplit(self._users).path,)

    def _first(self):
        return f"{self._users}/getAllTranscripts(meetingOrganizerUserId='{self._organizer}')/delta"

    def _resource_id(self, item):
        meeting, transcript = opaque_id(item.get('meetingId')), opaque_id(item.get('id'))
        return f'{meeting}~{transcript}'

    @staticmethod
    def _parse_resource_id(resource_id):
        if not isinstance(resource_id, str) or resource_id.count('~') != 1:
            raise ConnectorRejected('Invalid transcript resource')
        meeting, transcript = resource_id.split('~')
        return f'{opaque_id(meeting)}~{opaque_id(transcript)}'

    def _snapshot(self, resource_id, hint):
        meeting, transcript = resource_id.split('~')
        url = f'{self._users}/{meeting}/transcripts/{transcript}'
        metadata = self._reader.get_json(url)
        organizer = ((metadata.get('meetingOrganizer') or {}).get('user') or {}).get('id') if isinstance(metadata, dict) else None
        if not isinstance(metadata, dict) or metadata.get('id') != transcript or organizer != self._organizer:
            raise ConnectorRejected('Transcript identity mismatch')
        payload = self._reader.download(url + '/content?$format=text/vtt', max_bytes=MAX_PAYLOAD, accept='text/vtt')
        if not isinstance(payload, bytes) or not payload.lstrip(b'\xef\xbb\xbf').startswith(b'WEBVTT'):
            raise ConnectorRejected('Transcript is not WebVTT')
        revision = sha256(payload).hexdigest()
        return self._grant(resource_id, url, lambda d: d.get('id') == transcript, revision, 'text/vtt', payload)


class SharedMailboxAdapter(_DeltaAdapter):
    provider = 'microsoft-mailbox'

    def __init__(self, *, mailbox_id, folder_id, reader, access=None, sender_domains=()):
        super().__init__(reader, access)
        self._mailbox, self._folder = guid(mailbox_id), opaque_id(folder_id)
        self._senders = normalize_senders(sender_domains)  # empty: every sender (ADR-115)
        self.collection_id = f'{self._mailbox}!!{encode_part(self._folder)}'
        self._base = f'{GRAPH}/v1.0/users/{self._mailbox}'
        self._delta_prefix = urlsplit(f'{self._base}/mailFolders/{self._folder}/messages/delta').path
        self.graph_prefixes = (urlsplit(f'{self._base}/messages').path, urlsplit(f'{self._base}/mailFolders/{self._folder}/messages').path)

    def _first(self):
        return f'{self._base}/mailFolders/{self._folder}/messages/delta?$select=id,changeKey,parentFolderId'

    def _resource_id(self, item):
        return opaque_id(item.get('id'))

    _parse_resource_id = staticmethod(opaque_id)

    def _state(self, message):
        url = f'{self._base}/messages/{message}?$select=id,changeKey,parentFolderId'
        data = self._reader.get_json(url)
        if not isinstance(data, dict) or data.get('id') != message:
            raise ConnectorRejected('Mail message identity mismatch')
        if data.get('parentFolderId') != self._folder:
            return None
        change = data.get('changeKey')
        if not isinstance(change, str) or not change or len(change) > 512:
            raise ConnectorRejected('Mail message version unavailable')
        return change

    def _sender_domain(self, message):
        """Only the From address, read before the message itself, so mail from other senders is never downloaded."""
        data = self._reader.get_json(f'{self._base}/messages/{message}?$select=id,from')
        if not isinstance(data, dict) or data.get('id') != message:
            raise ConnectorRejected('Mail message identity mismatch')
        address = ((data.get('from') or {}).get('emailAddress') or {}).get('address')
        return sender_domain_of(address) if isinstance(address, str) else None

    def _snapshot(self, message, hint):
        change = self._state(message)
        if change is None:
            return ResourceSnapshot(message, 'deleted')  # moved out of the selected folder
        if self._senders and not senders_allowed(self._sender_domain(message), self._senders):
            return ResourceSnapshot(message, 'deleted')  # outside the owner's sender filter: never downloaded
        payload = self._reader.download(f'{self._base}/messages/{message}/$value', max_bytes=MAX_PAYLOAD, accept='message/rfc822')
        if not isinstance(payload, bytes) or not payload or self._state(message) != change:
            raise ConnectorRejected('Mail message changed during fetch')
        revision = sha256(change.encode()).hexdigest()
        return self._grant(message, f'{self._base}/messages/{message}?$select=id,changeKey,parentFolderId',
                           lambda d: d.get('id') == message and d.get('changeKey') == change, revision, 'message/rfc822', payload)


ADAPTERS = {a.provider: a for a in (TeamsChannelAdapter, MeetingTranscriptAdapter, SharedMailboxAdapter)}


def parse_collection(provider, collection_id) -> dict:
    """Constructor arguments from a stored collection identifier (the inverse of each collection_id)."""
    if not isinstance(collection_id, str) or not re.fullmatch(r'[A-Za-z0-9_!.-]{1,512}', collection_id):
        raise ConnectorRejected('Invalid collection identifier')
    if provider == MeetingTranscriptAdapter.provider:
        return dict(organizer_id=collection_id)
    if provider in (TeamsChannelAdapter.provider, SharedMailboxAdapter.provider) and collection_id.count('!!') == 1:
        owner, part = collection_id.split('!!')
        if provider == TeamsChannelAdapter.provider:
            return dict(team_id=owner, channel=decode_part(part))
        return dict(mailbox_id=owner, folder_id=decode_part(part))
    raise ConnectorRejected('Unsupported Microsoft collection')
