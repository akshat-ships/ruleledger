"""The approval gate every connector activation passes: an owner asked, a different reviewer or owner approved, both still active."""

from ruleledger.ingestion.connector_contract import ConnectorRejected

_APPROVED = '''SELECT r.collection_id,r.provider FROM connector_onboarding_requests r
    JOIN connector_admin_reviews d ON (d.organization_id,d.workspace_id,d.request_id)=(r.organization_id,r.workspace_id,r.id)
    WHERE (r.organization_id,r.workspace_id,r.id)=(%s,%s,%s) AND r.provider = ANY(%s) AND d.approved'''


def approved_request(connection, *, organization_id, workspace_id, request_id, providers):
    """(collection, provider) of an approved request for one of these providers, or None."""
    return connection.execute(_APPROVED, (organization_id, workspace_id, request_id, list(providers))).fetchone()


def lock_requester(cur, *, organization_id, workspace_id, request_id, collection, provider):
    """Locks the request and returns who asked; refused when the requester or approver is no longer active, or is the same person."""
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
    return actors[0]


def require_organization_admin(cur, *, organization_id, actor):
    if not cur.execute('''SELECT 1 FROM organization_admins a JOIN principals p ON (p.organization_id,p.id)=(a.organization_id,a.principal_id)
            WHERE a.organization_id=%s AND a.principal_id=%s AND a.active AND p.active''', (organization_id, actor.strip())).fetchone():
        raise ConnectorRejected('Only an organization administrator can name the readers group')
