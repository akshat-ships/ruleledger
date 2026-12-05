"""Connections as owners see them (M14): ask for a source from the link people already have, see where it stands.

Collection identifiers are provider IDs in an encoded alphabet nobody can type. Owners paste what Teams or Slack
gives them ("Get link to channel", the channel's address) or the IDs, and name the connection; this module turns
that into the canonical collection and files the same request as the API (`connector_onboarding`), which a
different administrator must approve before anything is read.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlsplit

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.persistence.connector_onboarding import request_microsoft_collection
from ruleledger.persistence.human_review import _actor

KINDS = {'microsoft-teams-channel': 'Teams channel', 'microsoft-mailbox': 'Shared mailbox folder', 'microsoft-drive': 'SharePoint or OneDrive library',
         'microsoft-teams-transcripts': 'Meeting transcripts of one organizer', 'slack-channel': 'Slack channel'}


class TargetInvalid(ValueError):
    pass


def _url(link):
    if not isinstance(link, str) or len(link) > 2000:
        raise TargetInvalid('Paste the link as copied')
    parts = urlsplit(link.strip())
    if parts.scheme != 'https':
        raise TargetInvalid('Paste the link as copied')
    return parts


def teams_channel_from_link(link: str) -> str:
    """Teams "Get link to channel": https://teams.microsoft.com/l/channel/<19:…@thread.tacv2>/<name>?groupId=<team>&tenantId=…"""
    from ruleledger.ingestion.microsoft_conversations import TeamsChannelAdapter
    parts = _url(link)
    match = re.fullmatch(r'/l/channel/([^/]+)/[^/]*', parts.path)
    team = (parse_qs(parts.query).get('groupId') or [None])[0]
    if parts.hostname not in ('teams.microsoft.com', 'teams.cloud.microsoft') or not match or not team:
        raise TargetInvalid('That is not a Teams channel link. In Teams: the channel ⋯ menu, Get link to channel.')
    try:
        return TeamsChannelAdapter(team_id=team, channel=unquote(match.group(1)), reader=None).collection_id
    except ConnectorRejected:
        raise TargetInvalid('That Teams link does not name a channel') from None


def slack_channel_from_link(link: str) -> str:
    """Slack in a browser: https://app.slack.com/client/<T…>/<C…> (the address bar while the channel is open)."""
    from ruleledger.ingestion.slack import SlackChannelAdapter
    parts = _url(link)
    match = re.fullmatch(r'/client/([^/]+)/([^/]+)/?', parts.path)
    if parts.hostname != 'app.slack.com' or not match:
        raise TargetInvalid('Open the channel in Slack in a browser and copy the address (app.slack.com/client/T…/C…)')
    try:
        return SlackChannelAdapter(team=match.group(1), channel=match.group(2)).collection_id
    except ConnectorRejected:
        raise TargetInvalid('That Slack address does not name a channel') from None


def collection_for(provider: str, *, link: str | None = None, collection_id: str | None = None) -> str:
    if provider not in KINDS:
        raise TargetInvalid('Unsupported kind of connection')
    if link:
        if provider == 'microsoft-teams-channel':
            return teams_channel_from_link(link)
        if provider == 'slack-channel':
            return slack_channel_from_link(link)
        raise TargetInvalid('For this kind of connection, enter the identifier your administrator gave you')
    if not collection_id:
        raise TargetInvalid('A link or an identifier is required')
    return collection_id


def request_connection(connection, *, organization_id, workspace_id, identity, provider, label, authorized, link=None, collection_id=None):
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 80:
        raise TargetInvalid('Give the connection a short name')
    collection = collection_for(provider, link=link, collection_id=collection_id)
    return request_microsoft_collection(connection, organization_id=organization_id, workspace_id=workspace_id, identity=identity,
                                        provider=provider, collection_id=collection, authorized=authorized, label=label.strip())


def list_connections(connection, *, organization_id, workspace_id, identity):
    """Owner: every requested connection, where it stands, and for live ones how fresh it is. No content, no cursors."""
    from ruleledger.persistence.connector_onboarding import list_microsoft_requests
    from ruleledger.persistence.connector_scheduler import health
    requests = list_microsoft_requests(connection, organization_id=organization_id, workspace_id=workspace_id, identity=identity)
    live = {h['connection_id']: h for h in health(connection, organization_id=organization_id, workspace_id=workspace_id, identity=identity)}
    with connection.transaction(), connection.cursor() as cur:
        _actor(cur, (organization_id, workspace_id), identity, ('owner',))
        cur.execute("""SELECT r.id,r.label,(SELECT count(*) FROM connector_resources s WHERE s.organization_id=r.organization_id
                AND s.connection_id=c.id AND s.status='active') FROM connector_onboarding_requests r
            LEFT JOIN connector_activations a ON (a.organization_id,a.workspace_id,a.request_id)=(r.organization_id,r.workspace_id,r.id)
            LEFT JOIN connector_connections c ON (c.organization_id,c.id)=(a.organization_id,a.connection_id)
            WHERE r.organization_id=%s AND r.workspace_id=%s""", (organization_id, workspace_id))
        extra = {rid: (label, sources) for rid, label, sources in cur.fetchall()}
    out = []
    for r in requests:
        label, sources = extra.get(r['request_id'], (None, 0))
        h = live.get(r['connection_id']) or {}
        out.append(dict(request_id=r['request_id'], provider=r['provider'], kind=KINDS.get(r['provider'], r['provider']),
                        label=label or KINDS.get(r['provider'], r['provider']), status=r['status'], requested_by=r['requested_by'],
                        requested_at=r['requested_at'], reviewed_at=r['reviewed_at'], sources=sources,
                        last_sync_at=h.get('last_sync_at'), failures=(h.get('sync_failures') or 0) + (h.get('refresh_failures') or 0),
                        last_error=h.get('last_error'), blocked_until=h.get('blocked_until')))
    return out
