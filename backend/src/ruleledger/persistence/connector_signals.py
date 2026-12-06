"""A provider said something changed in a connected collection: fetch it sooner (Teams bot, Slack events).

A signal carries no content and grants nothing. It marks one thread for refresh first (when known) or moves the
next sync to now; the connector then fetches through the provider's API with its own access proof. Signals only
ever make work earlier, never later, and do not override a throttling block (claim checks blocked_until).
"""

_SOONER_SYNC = """UPDATE connector_schedules SET next_sync_at=LEAST(next_sync_at,clock_timestamp())
    WHERE organization_id=%s AND connection_id=%s"""
_SOONER_REFRESH = """UPDATE connector_schedules SET next_refresh_at=LEAST(next_refresh_at,clock_timestamp())
    WHERE organization_id=%s AND connection_id=%s"""


def signal(connection, *, organization_id, provider, collection_id, resource_id, reply):
    """Governance role. Returns how many active connections were asked to look now (0 when none)."""
    signalled = 0
    with connection.transaction(), connection.cursor() as cur:
        cur.execute("""SELECT id FROM connector_connections WHERE organization_id=%s AND provider=%s AND collection_id=%s
            AND status IN ('active','degraded') AND paused_at IS NULL""", (organization_id, provider, collection_id))
        for (connection_id,) in cur.fetchall():
            known = False
            if reply:
                cur.execute("""UPDATE connector_resources SET refresh_requested_at=clock_timestamp() WHERE organization_id=%s
                    AND connection_id=%s AND provider_resource_id=%s AND status<>'deleted' RETURNING 1""", (organization_id, connection_id, resource_id))
                known = cur.fetchone() is not None
            cur.execute(_SOONER_REFRESH if known else _SOONER_SYNC, (organization_id, connection_id))
            signalled += 1
    return signalled
