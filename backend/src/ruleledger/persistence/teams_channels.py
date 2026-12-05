"""Teams in team scope: a channel message is a signal to fetch sooner, and where to send someone approval cards.

The bot sees every message in channels of teams it is installed in (resource-specific consent). It keeps none of
it: the message only tells the Teams channel connector, if that channel is connected, that its thread changed, so
the next worker pass fetches it through Graph with the connector's own access proof instead of waiting for the
next scheduled pass. Channels that are not connected are ignored.
"""

from __future__ import annotations

from uuid import UUID

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_conversations import channel_id, encode_part, guid, message_id

PROVIDER = 'microsoft-teams-channel'


def teams_issuer(tenant_id: str) -> str:
    """The identity-binding issuer for Teams users of one tenant (bindings are created by an administrator)."""
    return f'urn:ruleledger:teams:{UUID(tenant_id)}'

_SOONER_SYNC = """UPDATE connector_schedules SET next_sync_at=LEAST(next_sync_at,clock_timestamp())
    WHERE organization_id=%s AND connection_id=%s"""
_SOONER_REFRESH = """UPDATE connector_schedules SET next_refresh_at=LEAST(next_refresh_at,clock_timestamp())
    WHERE organization_id=%s AND connection_id=%s"""


def signal_channel_message(connection, *, organization_id, team_id, channel, root_message_id, reply):
    """Governance role. Returns how many connected collections were asked to look now (0 when not connected)."""
    try:
        collection = f'{guid(team_id)}!!{encode_part(channel_id(channel))}'
        root = message_id(root_message_id)
    except ConnectorRejected:
        return 0
    signalled = 0
    with connection.transaction(), connection.cursor() as cur:
        cur.execute("""SELECT id FROM connector_connections WHERE organization_id=%s AND provider=%s AND collection_id=%s
            AND status IN ('active','degraded')""", (organization_id, PROVIDER, collection))
        for (connection_id,) in cur.fetchall():
            known = False
            if reply:
                cur.execute("""UPDATE connector_resources SET refresh_requested_at=clock_timestamp() WHERE organization_id=%s
                    AND connection_id=%s AND provider_resource_id=%s AND status<>'deleted' RETURNING 1""", (organization_id, connection_id, root))
                known = cur.fetchone() is not None
            # Only ever earlier: a signal never postpones work or overrides a throttling block (claim checks blocked_until).
            cur.execute(_SOONER_REFRESH if known else _SOONER_SYNC, (organization_id, connection_id))
            signalled += 1
    return signalled


def remember_conversation(connection, *, organization_id, workspace_id, identity, service_url, conversation_id):
    """Answer role, the person's own row: where their one-to-one chat with the bot is (for approval cards).
    Only for people linked to a member of the workspace; nothing is kept about anyone else."""
    from ruleledger.persistence.answer_jobs import _principal
    if not isinstance(conversation_id, str) or not 0 < len(conversation_id) <= 400:
        return
    with connection.transaction():
        if _principal(connection, organization_id, workspace_id, identity) is None:
            return
        connection.execute("""INSERT INTO teams_conversations (organization_id,issuer,subject,service_url,conversation_id) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (organization_id,issuer,subject) DO UPDATE SET service_url=EXCLUDED.service_url,conversation_id=EXCLUDED.conversation_id,
            updated_at=clock_timestamp()""", (organization_id, identity.issuer, identity.subject, service_url, conversation_id))


def conversation_for(cur, organization_id, issuer, principal_id):
    """Worker: the principal's one-to-one bot chat, through their Teams identity binding. None if they never chatted."""
    cur.execute("""SELECT c.service_url,c.conversation_id FROM identity_bindings i JOIN teams_conversations c
            ON (c.organization_id,c.issuer,c.subject)=(i.organization_id,i.issuer,i.subject)
        WHERE i.organization_id=%s AND i.issuer=%s AND i.principal_id=%s AND i.active ORDER BY c.updated_at DESC LIMIT 1""",
                (organization_id, issuer, principal_id))
    return cur.fetchone()
