"""People as the organisation knows them (M38, ADR-114): names, departments and managers from the directory.

Principal IDs stay the identity everywhere; this module only turns them into what a person recognises (a name, a
department, a job title) and answers the structural questions approval chains ask: who is this person's manager,
their manager's manager, and which reviewers here share their department. Everything comes from records the
directory sync or SCIM wrote; nothing here edits them.
"""

from __future__ import annotations

# The newest record per principal (a live one first), so a retired person still shows by name in history.
_PROFILES = """SELECT DISTINCT ON (u.principal_id) u.principal_id,coalesce(u.display_name,u.user_name),u.department,u.job_title,u.id,
        u.manager_user_id,u.deleted_at IS NULL AND u.active
    FROM scim_users u WHERE u.organization_id=%s AND u.principal_id=ANY(%s)
    ORDER BY u.principal_id,u.deleted_at NULLS FIRST,u.updated_at DESC"""


def profiles(cur, organization_id, principals) -> dict:
    """{principal: {name, department, job_title}} for those the directory knows; others are left out."""
    principals = sorted({p for p in principals if isinstance(p, str)})
    if not principals:
        return {}
    cur.execute(_PROFILES, (organization_id, principals))
    return {p: {'name': n, 'department': d, 'job_title': t} for p, n, d, t, *_ in cur.fetchall()}


def names(cur, organization_id, workspace_id, principals) -> dict:
    """{principal: name} for people (from the directory) and client approvers (name and company)."""
    principals = sorted({p for p in principals if isinstance(p, str)})
    if not principals:
        return {}
    out = {p: v['name'] for p, v in profiles(cur, organization_id, principals).items() if v['name']}
    cur.execute("""SELECT principal_id,display_name,company FROM external_approvers WHERE organization_id=%s AND workspace_id=%s
        AND principal_id=ANY(%s)""", (organization_id, workspace_id, principals))
    out.update({p: f'{n} ({c})' for p, n, c in cur.fetchall()})
    return out


def name_fields(cur, organization_id, workspace_id, rows, *fields):
    """Add `<field>_name` next to each principal field (`author_id` -> `author_name`, `requested_by` ->
    `requested_by_name`): the name people recognise, or None when the directory doesn't know them (show the ID then)."""
    found = names(cur, organization_id, workspace_id, {r.get(f) for r in rows for f in fields})
    for row in rows:
        for f in fields:
            if f in row:
                row[(f[:-3] if f.endswith('_id') else f) + '_name'] = found.get(row[f]) if row[f] is not None else None
    return rows


_APPROVERS = """SELECT m.principal_id FROM workspace_memberships m JOIN principals p ON (p.organization_id,p.id)=(m.organization_id,m.principal_id)
    WHERE m.organization_id=%s AND m.workspace_id=%s AND m.principal_id=ANY(%s) AND m.active AND p.active AND m.role IN ('owner','reviewer')"""


def _approvers(cur, scope, principals):
    if not principals:
        return set()
    cur.execute(_APPROVERS, (*scope, sorted(principals)))
    return {r[0] for r in cur.fetchall()}


def _manager_of(cur, organization_id, principal):
    """The principal of this person's manager in the directory, if both are live records."""
    cur.execute("""SELECT m.principal_id FROM scim_users u JOIN scim_users m ON (m.organization_id,m.id)=(u.organization_id,u.manager_user_id)
        WHERE u.organization_id=%s AND u.principal_id=%s AND u.deleted_at IS NULL AND m.deleted_at IS NULL AND m.active""",
                (organization_id, principal))
    row = cur.fetchone()
    return row[0] if row else None


def structure_members(cur, scope, submitter, members_from) -> set[str]:
    """Who the organisation says should approve a change `submitter` made: only people who can approve in this
    workspace (active owners and reviewers), never the submitter. Empty when the structure names nobody usable."""
    organization_id = scope[0]
    if members_from == 'manager':
        found = {_manager_of(cur, organization_id, submitter)}
    elif members_from == 'skip_manager':
        manager = _manager_of(cur, organization_id, submitter)
        found = {_manager_of(cur, organization_id, manager)} if manager else set()
    elif members_from == 'department':
        mine = profiles(cur, organization_id, [submitter]).get(submitter, {}).get('department')
        if not mine:
            return set()
        cur.execute("""SELECT DISTINCT m.principal_id FROM workspace_memberships m JOIN principals p ON (p.organization_id,p.id)=(m.organization_id,m.principal_id)
            JOIN scim_users u ON (u.organization_id,u.principal_id)=(m.organization_id,m.principal_id) AND u.deleted_at IS NULL AND u.active
            WHERE m.organization_id=%s AND m.workspace_id=%s AND m.active AND p.active AND m.role IN ('owner','reviewer')
            AND lower(u.department)=lower(%s) ORDER BY m.principal_id LIMIT 20""", (*scope, mine))
        found = {r[0] for r in cur.fetchall()}
    else:
        raise ValueError('Unknown member source')
    found.discard(None)
    found.discard(submitter)
    return _approvers(cur, scope, found)


def search_members(cur, scope, actor, *, text=None, department=None, roles=('owner', 'reviewer'), limit=20):
    """Workspace members for a picker: by name, email or job title, optionally one department. People in the
    actor's own department come first; the actor is never offered to themselves."""
    mine = profiles(cur, scope[0], [actor]).get(actor, {}).get('department')
    like = None if not text else '%' + text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
    cur.execute("""SELECT m.principal_id,m.role,coalesce(u.display_name,u.user_name),u.department,u.job_title
        FROM workspace_memberships m JOIN principals p ON (p.organization_id,p.id)=(m.organization_id,m.principal_id)
        LEFT JOIN scim_users u ON (u.organization_id,u.principal_id)=(m.organization_id,m.principal_id) AND u.deleted_at IS NULL
        WHERE m.organization_id=%(org)s AND m.workspace_id=%(ws)s AND m.active AND p.active AND m.role=ANY(%(roles)s) AND m.principal_id<>%(actor)s
        AND (%(like)s::text IS NULL OR u.display_name ILIKE %(like)s OR u.email ILIKE %(like)s OR u.job_title ILIKE %(like)s OR m.principal_id ILIKE %(like)s)
        AND (%(department)s::text IS NULL OR lower(u.department)=lower(%(department)s))
        ORDER BY coalesce(%(mine)s::text IS NOT NULL AND lower(u.department)=lower(%(mine)s),false) DESC,lower(coalesce(u.display_name,m.principal_id))
        LIMIT %(limit)s""", {'org': scope[0], 'ws': scope[1], 'roles': list(roles), 'actor': actor, 'like': like, 'department': department or None,
                              'mine': mine, 'limit': limit})
    return [{'principal_id': p, 'role': r, 'name': n, 'department': d, 'job_title': t} for p, r, n, d, t in cur.fetchall()]


def departments(cur, scope) -> list[str]:
    """Departments of this workspace's members, for filters."""
    cur.execute("""SELECT DISTINCT u.department FROM workspace_memberships m JOIN scim_users u
            ON (u.organization_id,u.principal_id)=(m.organization_id,m.principal_id) AND u.deleted_at IS NULL
        WHERE m.organization_id=%s AND m.workspace_id=%s AND m.active AND u.department IS NOT NULL ORDER BY u.department LIMIT 200""", scope)
    return [r[0] for r in cur.fetchall()]
