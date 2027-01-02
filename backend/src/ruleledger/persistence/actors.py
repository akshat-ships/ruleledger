"""The first step of every workspace action: which person is asking, and do they hold a role that may do this."""

from ruleledger.persistence.publication import PublicationRejected


def workspace_actor(cur, scope, identity, roles):
    """The principal behind a verified identity, if they are an active member here with one of `roles`.

    Locks the identity link, the person and the membership until the surrounding transaction ends, so access cannot be
    removed halfway through an action. Every refusal looks the same and never says which check failed.
    """
    cur.execute('''SELECT p.id FROM identity_bindings i JOIN principals p ON (i.organization_id,i.principal_id)=(p.organization_id,p.id)
        JOIN workspace_memberships m ON (m.organization_id,m.principal_id)=(p.organization_id,p.id)
        WHERE i.organization_id=%s AND m.workspace_id=%s AND i.issuer=%s AND i.subject=%s AND i.active AND p.active AND m.active
        AND m.role=ANY(%s) FOR SHARE OF i,p,m''',(*scope,identity.issuer,identity.subject,list(roles)))
    row=cur.fetchone()
    if not row:
        raise PublicationRejected('Review unavailable')
    return row[0]


def workspace_owner(cur, scope, identity):
    return workspace_actor(cur, scope, identity, ('owner',))
