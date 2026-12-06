"""Shared mailboxes and SharePoint libraries for whole teams (M24, ADR-102): the audience is an Entra group.

The delegated model proves access with each consenting person's own token and stops at five people. Exchange
mailbox permissions (Full Access) are not exposed through Microsoft Graph, and SharePoint site groups cannot be
expanded through it either, so neither can be proven per person for a whole team. Instead the approving
administrator names the Entra group whose members read the collection (typically the group that has Full Access
to the shared mailbox, or the Microsoft 365 group behind a team site). The app reads that group's current members
(transitively) with its own application token (`GroupMember.Read.All`), and those members are the audience.

Safeguards:
- Only members of the connection's tenant directory are returned, by object ID; they become grants only through
  an identity binding to a Ruleledger person, never by name or email.
- A SharePoint library must be owned by that same group (`drive.owner.group`), checked at activation and on every
  sync. Each file must inherit its permissions: a file with unique permissions (broken inheritance, which is also
  how SharePoint records most item-level sharing) is withheld, because its readers may be a different set.
- Membership is re-read at most every few minutes; the scheduler's access refresh re-grants or revokes as members
  join and leave. Very large groups (over 1000 people) are refused.

What this cannot see: whether the group still has Full Access to the mailbox, or whether a site owner removed the
group's access from the whole library. Those rest on the administrator's statement at approval, which is recorded.
"""

from __future__ import annotations

from time import monotonic
from urllib.parse import urlsplit

from ruleledger.ingestion.connector_contract import AccessRevoked, ConnectorRejected
from ruleledger.ingestion.microsoft_conversations import GRAPH, SharedMailboxAdapter, _throttle_or, guid, parse_collection
from ruleledger.ingestion.microsoft_drive import GraphError, MicrosoftDriveAdapter, _segment
from ruleledger.ingestion.microsoft_transport import MicrosoftGraphReader, ScopedGraphReader, https_request
from ruleledger.ingestion.teams_membership import entra_issuer

PROVIDERS = (SharedMailboxAdapter.provider, MicrosoftDriveAdapter.provider)
MAX_MEMBER_PAGES = 20
MAX_MEMBERS = 1000
MEMBERSHIP_TTL = 300.0


class GroupMembers:
    """Current transitive user members of one Entra group, by object ID."""

    def __init__(self, *, tenant_id, group_id, token_source, enabled=False, request=https_request, clock=monotonic, ttl=MEMBERSHIP_TTL):
        if enabled is not True or getattr(token_source, 'tenant_id', None) != guid(tenant_id):
            raise ConnectorRejected('Group access disabled or tenant mismatch')
        self.tenant_id, self.group_id = guid(tenant_id), guid(group_id)
        self.identity_issuer = entra_issuer(self.tenant_id)
        self._base = f'{GRAPH}/v1.0/groups/{self.group_id}'
        self._members_path = urlsplit(self._base + '/transitiveMembers/microsoft.graph.user').path
        self._reader = ScopedGraphReader(prefixes=(urlsplit(self._base).path,), token_source=token_source, enabled=True, request=request)
        self._clock, self._ttl = clock, ttl
        self._cached: tuple[float, tuple[str, ...]] | None = None

    def group(self) -> dict:
        try:
            data = self._reader.get_json(self._base + '?$select=id,displayName')
        except GraphError as exc:
            _throttle_or(exc, None)
            raise ConnectorRejected('The app cannot read this group (GroupMember.Read.All granted?)') from None
        if not isinstance(data, dict) or data.get('id') != self.group_id or not isinstance(data.get('displayName'), str):
            raise ConnectorRejected('Malformed group')
        return data

    def members(self) -> tuple[str, ...]:
        now = self._clock()
        if self._cached is not None and now - self._cached[0] < self._ttl:
            return self._cached[1]
        url, found = self._base + '/transitiveMembers/microsoft.graph.user?$select=id', set()
        for _ in range(MAX_MEMBER_PAGES):
            try:
                page = self._reader.get_json(url, page_size=50)
            except GraphError as exc:
                _throttle_or(exc, None)
                if exc.status in (401, 403, 404):
                    raise AccessRevoked('Group membership unavailable') from None
                raise ConnectorRejected('Group members unavailable') from None
            if not isinstance(page, dict) or not isinstance(page.get('value'), list):
                raise ConnectorRejected('Malformed group members page')
            for member in page['value']:
                if not isinstance(member, dict) or member.get('@odata.type', '#microsoft.graph.user') != '#microsoft.graph.user':
                    continue
                try:
                    found.add(guid(member.get('id')))
                except ConnectorRejected:
                    continue
                if len(found) > MAX_MEMBERS:
                    raise ConnectorRejected('Group too large for one connection')
            url = page.get('@odata.nextLink')
            if url is None:
                members = tuple(sorted(found))
                self._cached = (now, members)
                return members
            p = urlsplit(url) if isinstance(url, str) else None
            if p is None or (p.scheme, p.netloc, p.path) != ('https', 'graph.microsoft.com', self._members_path):
                raise ConnectorRejected('Members continuation outside group')
        raise ConnectorRejected('Too many member pages')


class MailboxGroupAccess:
    """Who may read a message in the shared mailbox folder: the readers group's current members."""

    def __init__(self, members: GroupMembers):
        self.members, self.tenant_id, self.identity_issuer = members, members.tenant_id, members.identity_issuer

    def subjects(self, *, url, matches):
        return self.members.members() or None


class LibraryGroupAccess:
    """Who may read a file in a group-owned SharePoint library: the group's members, for files that inherit."""

    def __init__(self, members: GroupMembers, *, drive_id, token_source, request=https_request):
        self.members, self.tenant_id, self.identity_issuer = members, members.tenant_id, members.identity_issuer
        self.drive_id = _segment(drive_id)
        self._base = f'{GRAPH}/v1.0/drives/{self.drive_id}'
        self._reader = ScopedGraphReader(prefixes=(urlsplit(self._base).path,), token_source=token_source, enabled=True, request=request)

    def drive(self) -> dict:
        """The library and its owner; the owner must be the readers group."""
        try:
            data = self._reader.get_json(self._base + '?$select=id,driveType,owner')
        except GraphError as exc:
            _throttle_or(exc, None)
            if exc.status in (401, 403, 404):
                raise AccessRevoked('Library unavailable to the app (Sites.Selected read granted?)') from None
            raise ConnectorRejected('Library unavailable') from None
        owner = ((data or {}).get('owner') or {}).get('group') if isinstance(data, dict) else None
        if not isinstance(data, dict) or data.get('id') != self.drive_id or data.get('driveType') != 'documentLibrary':
            raise ConnectorRejected('Not a SharePoint document library')
        if not isinstance(owner, dict) or str(owner.get('id', '')).lower() != self.members.group_id:
            raise ConnectorRejected('This library is not owned by the readers group; connect it with individual consent instead')
        return data

    def inherits(self, item_id) -> bool:
        """True only when at least one of the file's permissions is inherited (no unique permissions)."""
        item = _segment(item_id)
        try:
            page = self._reader.get_json(f'{self._base}/items/{item}/permissions')
        except GraphError as exc:
            _throttle_or(exc, None)
            return False
        entries = page.get('value') if isinstance(page, dict) else None
        if not isinstance(entries, list) or '@odata.nextLink' in page:
            return False  # unknown or more than one page: treat as unique
        return any(isinstance(e, dict) and isinstance(e.get('inheritedFrom'), dict) and e['inheritedFrom'] for e in entries)

    def subjects(self, *, drive_id, item_id, etag):
        if drive_id != self.drive_id:
            return None
        self.drive()  # ownership can change; re-checked for every file
        if not self.inherits(item_id):
            return None
        return self.members.members() or None


def group_adapter(provider, collection_id, *, tenant_id, group_id, token_source, download_hosts=frozenset(), request=https_request,
                  clock=monotonic):
    """A mailbox or library adapter whose content and audience are both read with the app's own token."""
    members = GroupMembers(tenant_id=tenant_id, group_id=group_id, token_source=token_source, enabled=True, request=request, clock=clock)
    if provider == SharedMailboxAdapter.provider:
        args = parse_collection(provider, collection_id)
        prefixes = SharedMailboxAdapter(**args, reader=None).graph_prefixes
        reader = ScopedGraphReader(prefixes=prefixes, token_source=token_source, enabled=True, request=request)
        adapter = SharedMailboxAdapter(**args, reader=reader, access=MailboxGroupAccess(members))
    elif provider == MicrosoftDriveAdapter.provider:
        reader = MicrosoftGraphReader(drive_id=collection_id, token_source=token_source, download_hosts=download_hosts, enabled=True,
                                      request=request)
        access = LibraryGroupAccess(members, drive_id=collection_id, token_source=token_source, request=request)
        adapter = MicrosoftDriveAdapter(drive_id=collection_id, reader=reader, access=access)
    else:
        raise ConnectorRejected('Group access is for shared mailboxes and SharePoint libraries')
    if adapter.collection_id != collection_id:
        raise ConnectorRejected('Non-canonical collection identifier')
    adapter.group_members = members
    return adapter


def verify(adapter) -> dict:
    """Activation checks with the app's own token; outside any transaction."""
    members = adapter.group_members
    group = members.group()
    people = members.members()
    if not people:
        raise ConnectorRejected('The readers group has no members')
    if adapter.provider == MicrosoftDriveAdapter.provider:
        adapter._access.drive()
    adapter.fetch_page(None)  # the app can read the collection itself
    return dict(group_name=group['displayName'][:256], members=len(people))
