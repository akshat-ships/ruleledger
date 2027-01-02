"""Activating an approved Google shared drive or Gmail label request (M25, ADR-103).

Same gate as every connection: an owner asked, a different reviewer or owner approved, both still active, and an
organization administrator (ADR-101) names the readers group with a written statement. The group and the mailbox
must be in the deployment's Workspace domain. Checks run with the service account before anything is created; the
connection, schedule, activation and audit entry are then written in one transaction.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.google_workspace import (GMAIL_PROVIDER, GOOGLE_ISSUER, PROVIDERS, domain_of, email, google_adapter,
                                                   parse_collection, verify)
from ruleledger.ingestion.microsoft_transport import https_request
from ruleledger.persistence.audit import record
from ruleledger.persistence.connector_approval import approved_request, lock_requester, require_organization_admin


def _domain(value) -> str:
    domain = (value or '').strip().lower()
    email('check@' + domain)
    return domain


def activate_google_connection(connection, *, organization_id, workspace_id, request_id, domain, group, key_info, admin_subject, actor,
                               statement, request=https_request):
    domain, group, admin_subject = _domain(domain), email(group), email(admin_subject)
    if domain_of(group) != domain or domain_of(admin_subject) != domain:
        raise ConnectorRejected('The readers group and the directory administrator must be in your Workspace domain')
    if not isinstance(statement, str) or not 10 <= len(statement.strip()) <= 500:
        raise ConnectorRejected('State why this group may read the collection (for example: it is the shared drive\'s member group)')
    if not isinstance(actor, str) or not 1 <= len(actor.strip()) <= 200:
        raise ConnectorRejected('Name the administrator')
    row = approved_request(connection, organization_id=organization_id, workspace_id=workspace_id, request_id=request_id, providers=PROVIDERS)
    if not row:
        raise ConnectorRejected('No approved Google shared drive or Gmail label request with that ID')
    collection, provider = row
    if provider == GMAIL_PROVIDER and domain_of(parse_collection(provider, collection)['mailbox']) != domain:
        raise ConnectorRejected('The mailbox must be in your Workspace domain')
    adapter = google_adapter(provider, collection, key_info=key_info, admin_subject=admin_subject, group=group, request=request)
    proof = verify(adapter)
    verified_at = datetime.now(timezone.utc)
    with connection.transaction(), connection.cursor() as cur:
        requester = lock_requester(cur, organization_id=organization_id, workspace_id=workspace_id, request_id=request_id,
                                   collection=collection, provider=provider)
        require_organization_admin(cur, organization_id=organization_id, actor=actor)
        cur.execute('''SELECT a.connection_id,c.status,a.google_domain,a.readers_group_email FROM connector_activations a
            JOIN connector_connections c ON (c.organization_id,c.id)=(a.organization_id,a.connection_id)
            WHERE (a.organization_id,a.workspace_id,a.request_id)=(%s,%s,%s)''', (organization_id, workspace_id, request_id))
        existing = cur.fetchone()
        if existing:
            if existing[1] not in ('active', 'degraded') or existing[2] != domain or existing[3] != group:
                raise ConnectorRejected('Existing activation unavailable')
            return dict(connection_id=existing[0], **proof)
        connection_id = str(uuid4())
        cur.execute('''INSERT INTO connector_connections (organization_id,id,workspace_id,provider,collection_id,identity_issuer,approved_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''', (organization_id, connection_id, workspace_id, provider, collection, GOOGLE_ISSUER, requester))
        cur.execute('INSERT INTO connector_schedules (organization_id,connection_id) VALUES (%s,%s)', (organization_id, connection_id))
        cur.execute('''INSERT INTO connector_activations (organization_id,workspace_id,request_id,connection_id,provider,collection_id,google_domain,
            readers_group_email,readers_group_name,verified_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                    (organization_id, workspace_id, request_id, connection_id, provider, collection, domain, group, proof['group_name'], verified_at))
        record(cur, (organization_id, workspace_id), actor=actor.strip(), action='connection_activated_for_group', subject_type='connection',
               subject_id=connection_id, provider=provider, group=group, group_name=proof['group_name'], members=proof['members'],
               statement=statement.strip())
        return dict(connection_id=connection_id, provider=provider, **proof)


class GoogleAccessFactory:
    """For the worker: (organization, connection) -> adapter for activated Google connections. No calls on construction."""

    def __init__(self, *, organization_id, connection_factory, key_info_provider, admin_subject, domain, enabled=False, request=https_request):
        if enabled is not True or not callable(connection_factory) or not callable(key_info_provider):
            raise ConnectorRejected('Google runtime disabled')
        self._org, self._connect, self._key, self._request = organization_id, connection_factory, key_info_provider, request
        self._admin, self._domain = email(admin_subject), _domain(domain)

    def __call__(self, organization_id, connection_id):
        if organization_id != self._org:
            raise ConnectorRejected('Google runtime scope unavailable')
        with self._connect() as connection, connection.transaction(), connection.cursor() as cur:
            cur.execute('''SELECT a.provider,a.collection_id,a.google_domain,a.readers_group_email,c.identity_issuer,f.domains FROM connector_activations a
                JOIN connector_connections c ON (c.organization_id,c.id)=(a.organization_id,a.connection_id)
                LEFT JOIN connection_sender_filters f ON (f.organization_id,f.workspace_id,f.request_id)=(a.organization_id,a.workspace_id,a.request_id)
                WHERE a.organization_id=%s AND a.connection_id=%s AND a.provider = ANY(%s) AND c.status IN ('active','degraded')
                  AND c.collection_id=a.collection_id''', (organization_id, connection_id, list(PROVIDERS)))
            row = cur.fetchone()
        if not row:
            raise ConnectorRejected('Activated Google connection unavailable')
        provider, collection, domain, group, issuer, senders = row
        if issuer != GOOGLE_ISSUER or domain != self._domain:
            raise ConnectorRejected('Google domain mismatch')
        return google_adapter(provider, collection, key_info=self._key(), admin_subject=self._admin, group=group, request=self._request,
                              sender_domains=tuple(senders or ()) if provider == GMAIL_PROVIDER else ())
