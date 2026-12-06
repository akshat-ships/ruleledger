"""Activating an approved Teams channel request by membership (M17). Admin command only; no HTTP route.

Same gate as every connection: an owner asked for the channel, a different administrator approved it, both are
still active. Then the Teams app itself is checked with its own token: the channel exists and is not shared, its
members can be listed and include at least one person of this tenant, and its messages can be read. Only then is
the connection created, scheduled and recorded, in one transaction (same pattern as `slack_activation`).
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_conversations import guid
from ruleledger.ingestion.teams_membership import PROVIDER, entra_issuer, membership_adapter

_APPROVED = '''SELECT r.collection_id FROM connector_onboarding_requests r
    JOIN connector_admin_reviews d ON (d.organization_id,d.workspace_id,d.request_id)=(r.organization_id,r.workspace_id,r.id)
    WHERE (r.organization_id,r.workspace_id,r.id)=(%s,%s,%s) AND r.provider=%s AND d.approved'''


def verify_channel(adapter) -> dict:
    """Network checks with the app's own token; outside any transaction."""
    access = adapter.membership
    channel = access.channel()
    kind = channel['membershipType']
    if kind not in ('standard', 'private'):
        raise ConnectorRejected('Shared channels are not supported: their members span organizations')
    members = access.members()
    if not members:
        raise ConnectorRejected('No members of this organization found in the channel')
    adapter.fetch_page(None)  # the app can read the channel's messages (resource-specific consent granted)
    return dict(channel_kind=kind, members=len(members))


def activate_teams_channel(connection, *, organization_id, workspace_id, request_id, tenant_id, token_source):
    tenant = guid(tenant_id)
    row = connection.execute(_APPROVED, (organization_id, workspace_id, request_id, PROVIDER)).fetchone()
    if not row:
        raise ConnectorRejected('No approved Teams channel request with that ID')
    collection = row[0]
    adapter = membership_adapter(collection, tenant_id=tenant, token_source=token_source)
    proof = verify_channel(adapter)
    verified_at = datetime.now(timezone.utc)
    with connection.transaction(), connection.cursor() as cur:
        cur.execute('''SELECT r.requested_by FROM connector_onboarding_requests r
            JOIN connector_admin_reviews d ON (d.organization_id,d.workspace_id,d.request_id)=(r.organization_id,r.workspace_id,r.id)
            JOIN workspace_memberships o ON (o.organization_id,o.workspace_id,o.principal_id)=(r.organization_id,r.workspace_id,r.requested_by)
            JOIN workspace_memberships a ON (a.organization_id,a.workspace_id,a.principal_id)=(r.organization_id,r.workspace_id,d.reviewed_by)
            JOIN principals op ON (op.organization_id,op.id)=(o.organization_id,o.principal_id)
            JOIN principals ap ON (ap.organization_id,ap.id)=(a.organization_id,a.principal_id)
            WHERE (r.organization_id,r.workspace_id,r.id)=(%s,%s,%s) AND r.collection_id=%s AND r.provider=%s AND d.approved
            AND r.requested_by<>d.reviewed_by AND o.active AND o.role='owner' AND a.active AND a.role IN ('owner','reviewer')
            AND op.active AND ap.active FOR UPDATE OF r''', (organization_id, workspace_id, request_id, collection, PROVIDER))
        actors = cur.fetchone()
        if not actors:
            raise ConnectorRejected('Activation unavailable: requester or approver no longer active, or the same person')
        cur.execute('''SELECT a.connection_id,c.status,a.tenant_id::text,a.broker_registration_id FROM connector_activations a
            JOIN connector_connections c ON (c.organization_id,c.id)=(a.organization_id,a.connection_id)
            WHERE (a.organization_id,a.workspace_id,a.request_id)=(%s,%s,%s)''', (organization_id, workspace_id, request_id))
        existing = cur.fetchone()
        if existing:
            if existing[1] not in ('active', 'degraded') or existing[2] != tenant or existing[3] is not None:
                raise ConnectorRejected('Existing activation unavailable')
            return dict(connection_id=existing[0], **proof)
        connection_id = str(uuid4())
        cur.execute('''INSERT INTO connector_connections (organization_id,id,workspace_id,provider,collection_id,identity_issuer,approved_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''', (organization_id, connection_id, workspace_id, PROVIDER, collection, entra_issuer(tenant), actors[0]))
        cur.execute('INSERT INTO connector_schedules (organization_id,connection_id) VALUES (%s,%s)', (organization_id, connection_id))
        cur.execute('''INSERT INTO connector_activations (organization_id,workspace_id,request_id,connection_id,provider,collection_id,tenant_id,verified_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''', (organization_id, workspace_id, request_id, connection_id, PROVIDER, collection, tenant, verified_at))
        return dict(connection_id=connection_id, **proof)
