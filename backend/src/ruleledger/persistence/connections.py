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
from ruleledger.persistence.actors import workspace_actor
from ruleledger.persistence.connector_onboarding import request_microsoft_collection

KINDS = {'microsoft-teams-channel': 'Teams channel', 'microsoft-mailbox': 'Shared mailbox folder', 'microsoft-drive': 'SharePoint or OneDrive library',
         'microsoft-teams-transcripts': 'Meeting transcripts of one organizer', 'slack-channel': 'Slack channel',
         'google-drive': 'Google shared drive', 'gmail-label': 'Gmail label of a shared account'}


class TargetInvalid(ValueError):
    pass


# Mailbox kinds can be narrowed to named sender domains (M41, ADR-115).
MAIL_PROVIDERS = ('microsoft-mailbox', 'gmail-label')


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


def google_drive_from_link(link: str) -> str:
    """A shared drive opened in a browser: https://drive.google.com/drive/folders/<drive ID> (or /drive/u/0/folders/...)."""
    from ruleledger.ingestion.google_workspace import drive_id
    parts = _url(link)
    match = re.fullmatch(r'/drive(?:/u/[0-9]+)?/folders/([A-Za-z0-9_-]+)/?', parts.path)
    if parts.hostname != 'drive.google.com' or not match:
        raise TargetInvalid('Open the shared drive in Google Drive and copy the address (drive.google.com/drive/folders/…)')
    try:
        return drive_id(match.group(1))
    except ConnectorRejected:
        raise TargetInvalid('That address does not name a shared drive') from None


def collection_for(provider: str, *, link: str | None = None, collection_id: str | None = None) -> str:
    if provider not in KINDS:
        raise TargetInvalid('Unsupported kind of connection')
    if link:
        if provider == 'microsoft-teams-channel':
            return teams_channel_from_link(link)
        if provider == 'slack-channel':
            return slack_channel_from_link(link)
        if provider == 'google-drive':
            return google_drive_from_link(link)
        raise TargetInvalid('For this kind of connection, enter the identifier your administrator gave you')
    if not collection_id:
        raise TargetInvalid('A link or an identifier is required')
    return collection_id


def request_connection(connection, *, organization_id, workspace_id, identity, provider, label, authorized, link=None, collection_id=None,
                       sender_domains=None):
    """File the request. For a mailbox, the sender filter is stored with it, so the very first sync is already filtered."""
    from ruleledger.domain.sender_domains import SenderDomainsInvalid, normalize
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 80:
        raise TargetInvalid('Give the connection a short name')
    try:
        domains = normalize(sender_domains)
    except SenderDomainsInvalid as exc:
        raise TargetInvalid(str(exc)) from None
    if domains and provider not in MAIL_PROVIDERS:
        raise TargetInvalid('Sender domains apply only to mailbox connections')
    collection = collection_for(provider, link=link, collection_id=collection_id)
    with connection.transaction():
        result = request_microsoft_collection(connection, organization_id=organization_id, workspace_id=workspace_id, identity=identity,
                                              provider=provider, collection_id=collection, authorized=authorized, label=label.strip())
        if domains:
            with connection.cursor() as cur:
                owner = workspace_actor(cur, (organization_id, workspace_id), identity, ('owner',))
                # A repeated request keeps the filter already set; changing it is its own audited action.
                cur.execute('''INSERT INTO connection_sender_filters (organization_id,workspace_id,request_id,domains,set_by)
                    VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''', (organization_id, workspace_id, result['request_id'], list(domains), owner))
    return result


def set_sender_domains(connection, *, organization_id, workspace_id, identity, request_id, domains):
    """Owner: narrow (or widen back) a mailbox connection to named sender domains; an empty list reads every sender.

    The folder or label stays what the administrator approved, so this can never widen access beyond it. Mail already
    read from a domain taken off the list is retired at the next refresh, exactly like mail moved out of the folder,
    so rules quoting it stop being answered; the screen says so before saving.
    """
    from ruleledger.domain.sender_domains import SenderDomainsInvalid, normalize
    from ruleledger.persistence.audit import record
    try:
        clean = normalize(domains)
    except SenderDomainsInvalid as exc:
        raise TargetInvalid(str(exc)) from None
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = workspace_actor(cur, scope, identity, ('owner',))
        cur.execute('''SELECT r.provider,f.domains FROM connector_onboarding_requests r
            LEFT JOIN connection_sender_filters f ON (f.organization_id,f.workspace_id,f.request_id)=(r.organization_id,r.workspace_id,r.id)
            WHERE (r.organization_id,r.workspace_id,r.id)=(%s,%s,%s)''', (*scope, request_id))
        row = cur.fetchone()
        if row is None:
            raise ConnectionUnavailable('Connection unavailable')
        provider, before = row[0], tuple(row[1] or ())
        if provider not in MAIL_PROVIDERS:
            raise TargetInvalid('Sender domains apply only to mailbox connections')
        if before == clean:
            return dict(request_id=request_id, sender_domains=list(clean), changed=False)
        cur.execute('''INSERT INTO connection_sender_filters (organization_id,workspace_id,request_id,domains,set_by) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (organization_id,workspace_id,request_id) DO UPDATE SET domains=EXCLUDED.domains,set_by=EXCLUDED.set_by,set_at=clock_timestamp()''',
                    (*scope, request_id, list(clean), owner))
        # A live connection rechecks what it already read, so a narrowed filter takes effect now rather than on the next change.
        cur.execute('''UPDATE connector_schedules s SET next_sync_at=LEAST(s.next_sync_at,clock_timestamp()),
                next_refresh_at=LEAST(s.next_refresh_at,clock_timestamp())
            FROM connector_activations a WHERE a.organization_id=%s AND a.workspace_id=%s AND a.request_id=%s
              AND (s.organization_id,s.connection_id)=(a.organization_id,a.connection_id)''', (*scope, request_id))
        record(cur, scope, actor=owner, action='connection_senders_set', subject_type='connection', subject_id=request_id,
               before=list(before), after=list(clean))
    return dict(request_id=request_id, sender_domains=list(clean), changed=True)


def list_connections(connection, *, organization_id, workspace_id, identity):
    """Owner: every requested connection, where it stands, and for live ones how fresh it is. No content, no cursors."""
    from ruleledger.persistence.connector_onboarding import list_microsoft_requests
    from ruleledger.persistence.connector_scheduler import health
    requests = list_microsoft_requests(connection, organization_id=organization_id, workspace_id=workspace_id, identity=identity)
    live = {h['connection_id']: h for h in health(connection, organization_id=organization_id, workspace_id=workspace_id, identity=identity)}
    with connection.transaction(), connection.cursor() as cur:
        workspace_actor(cur, (organization_id, workspace_id), identity, ('owner',))
        cur.execute("""SELECT r.id,r.label,(SELECT count(*) FROM connector_resources s WHERE s.organization_id=r.organization_id
                AND s.connection_id=c.id AND s.status='active'),c.paused_at,
                CASE WHEN a.readers_group_name IS NOT NULL THEN 'Members of ' || a.readers_group_name
                     WHEN a.provider IN ('microsoft-teams-channel','slack-channel') AND a.broker_registration_id IS NULL THEN 'Channel members'
                     WHEN a.readers_group_email IS NOT NULL THEN 'Members of ' || a.readers_group_email
                     WHEN a.broker_registration_id IS NOT NULL THEN 'People who consented individually' END,
                f.domains
            FROM connector_onboarding_requests r
            LEFT JOIN connection_sender_filters f ON (f.organization_id,f.workspace_id,f.request_id)=(r.organization_id,r.workspace_id,r.id)
            LEFT JOIN connector_activations a ON (a.organization_id,a.workspace_id,a.request_id)=(r.organization_id,r.workspace_id,r.id)
            LEFT JOIN connector_connections c ON (c.organization_id,c.id)=(a.organization_id,a.connection_id)
            WHERE r.organization_id=%s AND r.workspace_id=%s""", (organization_id, workspace_id))
        extra = {rid: (label, sources, paused_at, readers, domains) for rid, label, sources, paused_at, readers, domains in cur.fetchall()}
        # What each live source has brought in (M47): when it last saw a new or changed item, how many this week, and how
        # the noise filter sorted its messages in the last 30 days. Counts only; no content.
        cur.execute("""SELECT r.connection_id,max(r.observed_at),count(*) FILTER (WHERE r.observed_at>statement_timestamp()-interval '7 days')
            FROM connector_resources r JOIN connector_connections c ON (c.organization_id,c.id)=(r.organization_id,r.connection_id)
            WHERE r.organization_id=%s AND c.workspace_id=%s AND r.status='active' GROUP BY r.connection_id""", (organization_id, workspace_id))
        seen = {cid: (last, week) for cid, last, week in cur.fetchall()}
        cur.execute("""SELECT r.connection_id,
                count(*) FILTER (WHERE t.label IN ('decision','proposal','practice')),count(*) FILTER (WHERE t.label='question'),
                count(*) FILTER (WHERE t.label='discussion'),count(*) FILTER (WHERE t.label IN ('noise','spoof'))
            FROM connector_resources r JOIN connector_connections c ON (c.organization_id,c.id)=(r.organization_id,r.connection_id)
            JOIN message_triage t ON (t.organization_id,t.workspace_id,t.source_id)=(r.organization_id,c.workspace_id,r.source_id)
            WHERE r.organization_id=%s AND c.workspace_id=%s AND t.decided_at>statement_timestamp()-interval '30 days'
            GROUP BY r.connection_id""", (organization_id, workspace_id))
        sorted_ = {cid: dict(kept=k, questions=q, discussion=d, dropped=n) for cid, k, q, d, n in cur.fetchall()}
        from ruleledger.persistence.people import names
        who = names(cur, organization_id, workspace_id, {r['requested_by'] for r in requests})
    out = []
    for r in requests:
        label, sources, paused_at, readers, domains = extra.get(r['request_id'], (None, 0, None, None, None))
        h = live.get(r['connection_id']) or {}
        last_change, week = seen.get(r['connection_id'], (None, 0))
        out.append(dict(request_id=r['request_id'], provider=r['provider'], kind=KINDS.get(r['provider'], r['provider']),
                        label=label or KINDS.get(r['provider'], r['provider']), status=r['status'], requested_by=r['requested_by'], requested_by_name=who.get(r['requested_by']),
                        requested_at=r['requested_at'], reviewed_at=r['reviewed_at'], sources=sources,
                        last_sync_at=h.get('last_sync_at'), failures=(h.get('sync_failures') or 0) + (h.get('refresh_failures') or 0),
                        last_error=h.get('last_error'), blocked_until=h.get('blocked_until'), paused_at=paused_at,
                        readers=readers, sender_domains=list(domains or []) if r['provider'] in MAIL_PROVIDERS else None,
                        collection_id=r['collection_id'], next_sync_at=h.get('next_sync_at'), last_change_at=last_change,
                        changed_7d=week, waiting=h.get('due_resources') or 0,
                        triage_30d=sorted_.get(r['connection_id'], dict(kept=0, questions=0, discussion=0, dropped=0)) if r['connection_id'] else None))
    return out


# --- Switching a connection off (M16) -------------------------------------------------------------------------------
# Pause: nothing more is fetched and provider signals are ignored; everything already read stays citable. Resume
# fetches what was missed. Disconnect is permanent: the connection stops and everyone's access to the messages it
# brought in is withdrawn, so published rules quoting them drop out of answers (answers never show a rule whose
# evidence the reader may not open). The owner sees that list first and must confirm its size.

class ConnectionUnavailable(LookupError):
    """No such connection in this workspace (or not yet activated)."""


class ConnectionStateConflict(ValueError):
    """The connection changed since the owner looked (a different number of rules would be affected)."""


_CONNECTION = """SELECT c.id,c.status,c.paused_at FROM connector_activations a
    JOIN connector_connections c ON (c.organization_id,c.id)=(a.organization_id,a.connection_id)
    WHERE a.organization_id=%s AND a.workspace_id=%s AND a.request_id=%s"""
_CONNECTION_LOCKED = _CONNECTION + ' FOR UPDATE OF c'


def _connection(cur, organization_id, workspace_id, request_id, *, lock=False):
    cur.execute(_CONNECTION_LOCKED if lock else _CONNECTION, (organization_id, workspace_id, request_id))
    row = cur.fetchone()
    if row is None:
        raise ConnectionUnavailable('Connection unavailable')
    return row


_AFFECTED = """SELECT c.id,v.statement FROM claim_versions v JOIN claims c ON (c.organization_id,c.workspace_id,c.id)=(v.organization_id,v.workspace_id,v.claim_id)
    WHERE v.organization_id=%s AND v.workspace_id=%s AND v.retracted_at IS NULL
      AND tstzrange(v.valid_from,v.valid_to,'[)') @> statement_timestamp()
      AND EXISTS (SELECT 1 FROM version_evidence e JOIN connector_resources r ON (r.organization_id,r.source_id)=(e.organization_id,e.source_id)
          WHERE (e.organization_id,e.workspace_id,e.version_id)=(v.organization_id,v.workspace_id,v.id) AND r.connection_id=%s)
    ORDER BY v.recorded_at DESC,c.id"""


def _affected(cur, organization_id, workspace_id, connection_id):
    cur.execute(_AFFECTED, (organization_id, workspace_id, connection_id))
    return cur.fetchall()


def disconnect_impact(connection, *, organization_id, workspace_id, identity, request_id):
    """Owner: what a disconnect would take away. Current rules that quote this connection, with up to 10 statements."""
    with connection.transaction(), connection.cursor() as cur:
        workspace_actor(cur, (organization_id, workspace_id), identity, ('owner',))
        connection_id, status, paused_at = _connection(cur, organization_id, workspace_id, request_id)
        cur.execute("SELECT count(*) FROM connector_resources WHERE organization_id=%s AND connection_id=%s AND status='active'",
                    (organization_id, connection_id))
        sources = cur.fetchone()[0]
        rules = _affected(cur, organization_id, workspace_id, connection_id)
    return dict(request_id=request_id, status=status, paused=paused_at is not None, sources=sources,
                rules=len(rules), examples=[statement for _, statement in rules[:10]])


def set_paused(connection, *, organization_id, workspace_id, identity, request_id, paused: bool):
    """Owner: stop or restart fetching. Idempotent; a disconnected connection cannot be paused or resumed."""
    from ruleledger.persistence.audit import record
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = workspace_actor(cur, scope, identity, ('owner',))
        connection_id, status, paused_at = _connection(cur, *scope, request_id, lock=True)
        if status not in ('active', 'degraded'):
            raise ConnectionStateConflict('This connection is no longer live')
        if (paused_at is not None) == paused:
            return dict(request_id=request_id, paused=paused, changed=False)
        cur.execute("""UPDATE connector_connections SET paused_at=CASE WHEN %s THEN clock_timestamp() END,paused_by=%s
            WHERE organization_id=%s AND id=%s""", (paused, owner if paused else None, organization_id, connection_id))
        if not paused:  # catch up on what was missed, starting now
            cur.execute("""UPDATE connector_schedules SET next_sync_at=LEAST(next_sync_at,clock_timestamp())
                WHERE organization_id=%s AND connection_id=%s""", (organization_id, connection_id))
        record(cur, scope, actor=owner, action='connection_paused' if paused else 'connection_resumed',
               subject_type='connection', subject_id=request_id)
    return dict(request_id=request_id, paused=paused, changed=True)


def disconnect_connection(connection, *, organization_id, workspace_id, identity, request_id, expected_rules: int, reason: str):
    """Owner: stop for good and withdraw access to its evidence. Refused if the impact changed since it was shown."""
    from ruleledger.persistence.audit import record
    from ruleledger.persistence.connectors import _revoke
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise TargetInvalid('Say why the connection is being disconnected')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = workspace_actor(cur, scope, identity, ('owner',))
        connection_id, status, _ = _connection(cur, *scope, request_id, lock=True)
        if status not in ('active', 'degraded'):
            raise ConnectionStateConflict('This connection is already off')
        rules = _affected(cur, organization_id, workspace_id, connection_id)
        if len(rules) != expected_rules:
            raise ConnectionStateConflict(f'{len(rules)} current rules now quote this connection, not {expected_rules}. Check the list again.')
        cur.execute("""UPDATE connector_connections SET status='disconnected',generation=generation+1,paused_at=NULL,paused_by=NULL
            WHERE organization_id=%s AND id=%s""", (organization_id, connection_id))
        _revoke(cur, organization_id, connection_id)
        record(cur, scope, actor=owner, action='connection_disconnected', subject_type='connection', subject_id=request_id,
               rules_withdrawn=len(rules), claims=[claim for claim, _ in rules][:100], reason=reason.strip())
    return dict(request_id=request_id, status='disconnected', rules_withdrawn=len(rules))
