"""Activating an approved shared-mailbox or SharePoint-library request with a readers group (M24, ADR-102).

Administrator command only. Same gate as every connection: an owner asked for it, a different reviewer or owner
approved it, both still active. An organization administrator (ADR-101) then names the Entra group whose members read the collection;
the app checks with its own token that the group exists and has members, that a library is owned by that group,
and that it can read the collection. Only then is the connection created, scheduled and recorded, in one
transaction, with the group and the administrator's statement in the audit trail.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.group_access import PROVIDERS, group_adapter, verify
from ruleledger.ingestion.microsoft_conversations import guid
from ruleledger.ingestion.microsoft_transport import https_request
from ruleledger.ingestion.teams_membership import entra_issuer
from ruleledger.persistence.audit import record

_APPROVED = '''SELECT r.collection_id,r.provider FROM connector_onboarding_requests r
    JOIN connector_admin_reviews d ON (d.organization_id,d.workspace_id,d.request_id)=(r.organization_id,r.workspace_id,r.id)
    WHERE (r.organization_id,r.workspace_id,r.id)=(%s,%s,%s) AND r.provider = ANY(%s) AND d.approved'''


def activate_group_connection(connection, *, organization_id, workspace_id, request_id, tenant_id, group_id, token_source, actor,
                              statement, download_hosts=frozenset(), request=https_request):
    tenant, group = guid(tenant_id), guid(group_id)
    if not isinstance(statement, str) or not 10 <= len(statement.strip()) <= 500:
        raise ConnectorRejected('State why this group may read the collection (for example: has Full Access to the mailbox)')
    if not isinstance(actor, str) or not 1 <= len(actor.strip()) <= 200:
        raise ConnectorRejected('Name the administrator')
    row = connection.execute(_APPROVED, (organization_id, workspace_id, request_id, list(PROVIDERS))).fetchone()
    if not row:
        raise ConnectorRejected('No approved shared mailbox or library request with that ID')
    collection, provider = row
    adapter = group_adapter(provider, collection, tenant_id=tenant, group_id=group, token_source=token_source, download_hosts=download_hosts,
                            request=request)
    proof = verify(adapter)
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
            AND op.active AND ap.active FOR UPDATE OF r''', (organization_id, workspace_id, request_id, collection, provider))
        actors = cur.fetchone()
        if not actors:
            raise ConnectorRejected('Activation unavailable: requester or approver no longer active, or the same person')
        if not cur.execute('''SELECT 1 FROM organization_admins a JOIN principals p ON (p.organization_id,p.id)=(a.organization_id,a.principal_id)
                WHERE a.organization_id=%s AND a.principal_id=%s AND a.active AND p.active''', (organization_id, actor.strip())).fetchone():
            raise ConnectorRejected('Only an organization administrator can name the readers group')
        cur.execute('''SELECT a.connection_id,c.status,a.tenant_id::text,a.readers_group_id::text FROM connector_activations a
            JOIN connector_connections c ON (c.organization_id,c.id)=(a.organization_id,a.connection_id)
            WHERE (a.organization_id,a.workspace_id,a.request_id)=(%s,%s,%s)''', (organization_id, workspace_id, request_id))
        existing = cur.fetchone()
        if existing:
            if existing[1] not in ('active', 'degraded') or existing[2] != tenant or existing[3] != group:
                raise ConnectorRejected('Existing activation unavailable')
            return dict(connection_id=existing[0], **proof)
        connection_id = str(uuid4())
        cur.execute('''INSERT INTO connector_connections (organization_id,id,workspace_id,provider,collection_id,identity_issuer,approved_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''', (organization_id, connection_id, workspace_id, provider, collection, entra_issuer(tenant), actors[0]))
        cur.execute('INSERT INTO connector_schedules (organization_id,connection_id) VALUES (%s,%s)', (organization_id, connection_id))
        cur.execute('''INSERT INTO connector_activations (organization_id,workspace_id,request_id,connection_id,provider,collection_id,tenant_id,
            readers_group_id,readers_group_name,verified_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                    (organization_id, workspace_id, request_id, connection_id, provider, collection, tenant, group, proof['group_name'], verified_at))
        record(cur, (organization_id, workspace_id), actor=actor.strip(), action='connection_activated_for_group', subject_type='connection',
               subject_id=connection_id, provider=provider, group_id=group, group_name=proof['group_name'], members=proof['members'],
               statement=statement.strip())
        return dict(connection_id=connection_id, provider=provider, **proof)


class GroupAccessFactory:
    """For the worker: (organization, connection) -> adapter, for connections activated with a readers group.

    `app_token_for_tenant(tenant_id)` returns the deployment's application token source for that tenant. Nothing
    calls Microsoft on construction.
    """

    def __init__(self, *, organization_id, connection_factory, app_token_for_tenant, download_hosts=frozenset(), enabled=False,
                 request=https_request):
        if enabled is not True or not callable(connection_factory) or not callable(app_token_for_tenant):
            raise ConnectorRejected('Group access runtime disabled')
        self._org, self._connect, self._app, self._hosts, self._request = organization_id, connection_factory, app_token_for_tenant, download_hosts, request

    def __call__(self, organization_id, connection_id):
        if organization_id != self._org:
            raise ConnectorRejected('Group access runtime scope unavailable')
        with self._connect() as connection, connection.transaction(), connection.cursor() as cur:
            cur.execute('''SELECT a.provider,a.collection_id,a.tenant_id::text,a.readers_group_id::text,c.identity_issuer FROM connector_activations a
                JOIN connector_connections c ON (c.organization_id,c.id)=(a.organization_id,a.connection_id)
                WHERE a.organization_id=%s AND a.connection_id=%s AND a.provider = ANY(%s) AND a.broker_registration_id IS NULL
                  AND a.readers_group_id IS NOT NULL AND c.status IN ('active','degraded') AND c.collection_id=a.collection_id''',
                        (organization_id, connection_id, list(PROVIDERS)))
            row = cur.fetchone()
        if not row:
            raise ConnectorRejected('Activated group connection unavailable')
        provider, collection, tenant, group, issuer = row
        if issuer != entra_issuer(tenant):
            raise ConnectorRejected('Microsoft issuer mismatch')
        token_source = self._app(tenant)
        if getattr(token_source, 'tenant_id', None) != tenant:
            raise ConnectorRejected('Application tenant mismatch')
        return group_adapter(provider, collection, tenant_id=tenant, group_id=group, token_source=token_source, download_hosts=self._hosts,
                             request=self._request)
