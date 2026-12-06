"""Teams channels by membership (M17): the people who may see a channel's threads are the channel's members.

The delegated model (`microsoft_access.DelegatedConversationAccess`) proves access with each consenting
employee's own token and is capped at five people, which no real team can use for its Teams channel. For a
channel the audience is well defined: its members (for a standard channel, the team's members; for a private
channel, the channel's own members). The Teams app reads them with its own application token, from resource-
specific consent the team owner grants when adding the app (`ChannelMember.Read.Group`), the same way it reads
the messages (`ChannelMessage.Read.Group`). No user tokens, no per-person sign-in.

Only members of the connection's own tenant are returned (guests from other tenants and shared-channel
participants are left out); they become grants only when an identity binding maps them to a Ruleledger person.
Membership is re-read at most every few minutes, and the scheduler's access refresh re-grants or revokes each
thread as membership changes. Shared channels are refused at activation: their audience spans tenants.
"""

from __future__ import annotations

from time import monotonic
from urllib.parse import quote, urlsplit

from ruleledger.ingestion.connector_contract import AccessRevoked, ConnectorRejected
from ruleledger.ingestion.microsoft_conversations import GRAPH, TeamsChannelAdapter, _throttle_or, channel_id, guid, parse_collection
from ruleledger.ingestion.microsoft_drive import GraphError
from ruleledger.ingestion.microsoft_transport import ScopedGraphReader, https_request

PROVIDER = TeamsChannelAdapter.provider
MAX_MEMBER_PAGES = 20
MAX_MEMBERS = 1000
MEMBERSHIP_TTL = 300.0  # seconds a membership list is reused within one adapter


def entra_issuer(tenant_id: str) -> str:
    """The identity-binding issuer for people signed in with Microsoft Entra ID (web app, API)."""
    return f'https://login.microsoftonline.com/{guid(tenant_id)}/v2.0'


class TeamsChannelMembers:
    """Effective access for one Teams channel: its current members in the connection's tenant, by object ID."""

    def __init__(self, *, tenant_id, team_id, channel, token_source, enabled=False, request=https_request,
                 clock=monotonic, ttl=MEMBERSHIP_TTL):
        if enabled is not True or getattr(token_source, 'tenant_id', None) != guid(tenant_id):
            raise ConnectorRejected('Teams membership access disabled or tenant mismatch')
        self.tenant_id = guid(tenant_id)
        self.identity_issuer = entra_issuer(self.tenant_id)
        team, channel = guid(team_id), channel_id(channel)
        self._base = f'{GRAPH}/v1.0/teams/{team}/channels/{quote(channel, safe=":@")}'
        self._members_path = urlsplit(self._base + '/members').path
        self._reader = ScopedGraphReader(prefixes=(urlsplit(self._base).path,), token_source=token_source, enabled=True, request=request)
        self._clock, self._ttl = clock, ttl
        self._cached: tuple[float, tuple[str, ...]] | None = None

    def channel(self) -> dict:
        """The channel's own record (membershipType decides whether membership is a usable audience)."""
        try:
            data = self._reader.get_json(self._base)
        except GraphError as exc:
            _throttle_or(exc, None)
            raise ConnectorRejected('The Teams app cannot see this channel (is it added to the team?)') from None
        if not isinstance(data, dict) or not isinstance(data.get('membershipType'), str):
            raise ConnectorRejected('Malformed Teams channel')
        return data

    def members(self) -> tuple[str, ...]:
        now = self._clock()
        if self._cached is not None and now - self._cached[0] < self._ttl:
            return self._cached[1]
        url, found = self._base + '/members', set()
        for _ in range(MAX_MEMBER_PAGES):
            try:
                page = self._reader.get_json(url)
            except GraphError as exc:
                _throttle_or(exc, None)
                if exc.status in (401, 403, 404):
                    raise AccessRevoked('Teams channel membership unavailable') from None
                raise ConnectorRejected('Teams members unavailable') from None
            if not isinstance(page, dict) or not isinstance(page.get('value'), list):
                raise ConnectorRejected('Malformed Teams members page')
            for member in page['value']:
                if not isinstance(member, dict) or member.get('@odata.type') != '#microsoft.graph.aadUserConversationMember':
                    continue
                if str(member.get('tenantId', '')).lower() != self.tenant_id:
                    continue  # guests from other tenants, shared-channel participants
                try:
                    found.add(guid(member.get('userId')))
                except ConnectorRejected:
                    continue
                if len(found) > MAX_MEMBERS:
                    raise ConnectorRejected('Channel too large for one connection')
            url = page.get('@odata.nextLink')
            if url is None:
                members = tuple(sorted(found))
                self._cached = (now, members)
                return members
            p = urlsplit(url) if isinstance(url, str) else None
            if p is None or (p.scheme, p.netloc, p.path) != ('https', 'graph.microsoft.com', self._members_path):
                raise ConnectorRejected('Members continuation outside channel')
        raise ConnectorRejected('Too many member pages')

    def subjects(self, *, url, matches):
        """Who may see one thread: every current member. The thread itself was read with the app's own token."""
        return self.members() or None


def membership_adapter(collection_id, *, tenant_id, token_source, request=https_request, clock=monotonic):
    """A Teams channel adapter whose messages and members are both read with the Teams app's own token."""
    args = parse_collection(PROVIDER, collection_id)
    prefixes = TeamsChannelAdapter(**args, reader=None).graph_prefixes
    reader = ScopedGraphReader(prefixes=prefixes, token_source=token_source, enabled=True, request=request)
    access = TeamsChannelMembers(tenant_id=tenant_id, token_source=token_source, enabled=True, request=request, clock=clock, **args)
    adapter = TeamsChannelAdapter(**args, reader=reader, access=access)
    if adapter.collection_id != collection_id:
        raise ConnectorRejected('Non-canonical collection identifier')
    adapter.membership = access  # for activation checks
    return adapter


class TeamsMembershipFactory:
    """For the worker: (organization, connection) -> adapter, for Teams channels activated by membership only.

    `app_token_for_tenant(tenant_id)` returns the deployment's application token source for that tenant
    (`microsoft_transport.EntraApplicationToken`). Nothing calls Microsoft on construction.
    """

    def __init__(self, *, organization_id, connection_factory, app_token_for_tenant, enabled=False, request=https_request):
        if enabled is not True or not callable(connection_factory) or not callable(app_token_for_tenant):
            raise ConnectorRejected('Teams membership runtime disabled')
        self._org, self._connect, self._app, self._request = organization_id, connection_factory, app_token_for_tenant, request

    def __call__(self, organization_id, connection_id):
        if organization_id != self._org:
            raise ConnectorRejected('Teams runtime scope unavailable')
        with self._connect() as connection, connection.transaction(), connection.cursor() as cur:
            cur.execute('''SELECT a.collection_id,a.tenant_id::text,c.identity_issuer FROM connector_activations a
                JOIN connector_connections c ON (c.organization_id,c.id)=(a.organization_id,a.connection_id)
                WHERE a.organization_id=%s AND a.connection_id=%s AND a.provider=%s AND a.broker_registration_id IS NULL
                  AND c.status IN ('active','degraded') AND c.collection_id=a.collection_id''', (organization_id, connection_id, PROVIDER))
            row = cur.fetchone()
        if not row:
            raise ConnectorRejected('Activated Teams membership connection unavailable')
        collection, tenant, issuer = row
        if issuer != entra_issuer(tenant):
            raise ConnectorRejected('Teams issuer mismatch')
        token_source = self._app(tenant)
        if getattr(token_source, 'tenant_id', None) != tenant:
            raise ConnectorRejected('Application tenant mismatch')
        return membership_adapter(collection, tenant_id=tenant, token_source=token_source, request=self._request)
