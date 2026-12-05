"""Activating an approved Slack channel request (M13). Admin command only; no HTTP route.

Same gate as Microsoft collections: an owner requested the channel, a different administrator approved it, both
are still active. Then the Slack app itself is checked (the token is for this workspace and can read the channel)
before the connection is created, scheduled and recorded, in one transaction.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.slack import PROVIDER, SlackChannelAdapter, parse_collection


def activate_slack(connection, *, organization_id, workspace_id, request_id, client):
    row = connection.execute('''SELECT r.collection_id FROM connector_onboarding_requests r
        JOIN connector_admin_reviews d ON (d.organization_id,d.workspace_id,d.request_id)=(r.organization_id,r.workspace_id,r.id)
        WHERE (r.organization_id,r.workspace_id,r.id)=(%s,%s,%s) AND r.provider=%s AND d.approved''',
                             (organization_id, workspace_id, request_id, PROVIDER)).fetchone()
    if not row:
        raise ConnectorRejected('No approved Slack channel request with that ID')
    collection = row[0]
    adapter = SlackChannelAdapter(**parse_collection(collection), client=client)
    if adapter.collection_id != collection:
        raise ConnectorRejected('Non-canonical Slack collection')
    proof = adapter.verify()  # outside the transaction: a network call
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
        cur.execute('''SELECT a.connection_id,c.status FROM connector_activations a JOIN connector_connections c
            ON (c.organization_id,c.id)=(a.organization_id,a.connection_id) WHERE (a.organization_id,a.workspace_id,a.request_id)=(%s,%s,%s)''',
                    (organization_id, workspace_id, request_id))
        existing = cur.fetchone()
        if existing:
            if existing[1] not in ('active', 'degraded'):
                raise ConnectorRejected('Existing activation unavailable')
            return dict(connection_id=existing[0], **proof)
        connection_id = str(uuid4())
        cur.execute('''INSERT INTO connector_connections (organization_id,id,workspace_id,provider,collection_id,identity_issuer,approved_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''', (organization_id, connection_id, workspace_id, PROVIDER, collection, adapter.identity_issuer, actors[0]))
        cur.execute('INSERT INTO connector_schedules (organization_id,connection_id) VALUES (%s,%s)', (organization_id, connection_id))
        cur.execute('''INSERT INTO connector_activations (organization_id,workspace_id,request_id,connection_id,provider,collection_id,slack_team_id,verified_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''', (organization_id, workspace_id, request_id, connection_id, PROVIDER, collection, adapter.team, verified_at))
        return dict(connection_id=connection_id, **proof)


def slack_adapter_factory(connection_lookup, client):
    """For the worker: (organization, connection) -> SlackChannelAdapter, from the stored collection only."""
    def factory(organization_id, connection_id):
        provider, collection = connection_lookup(organization_id, connection_id)
        if provider != PROVIDER:
            raise ConnectorRejected('Not a Slack connection')
        return SlackChannelAdapter(**parse_collection(collection), client=client)
    return factory
