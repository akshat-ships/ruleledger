"""Administration in the app (M23, ADR-101): people, roles, suspensions, chat accounts, retention, operations.

Only organization administrators reach these functions; who is one is granted from the command line. Each action
reuses the operator's audited implementation (suspension, provisioning, admin links, retention), so the app and the
command line behave the same. Purging a source and erasing a person stay command-line only: they cannot be undone
and need two named people plus object-store rights.
"""

import json
from uuid import uuid4

from ruleledger.persistence.authorization import IdentityReference


class AdminDenied(PermissionError):
    pass


class AdminRequestRejected(ValueError):
    pass


def _admin(cur, organization_id, identity: IdentityReference) -> str:
    row = cur.execute('''SELECT a.principal_id FROM identity_bindings b
        JOIN principals p ON (p.organization_id,p.id)=(b.organization_id,b.principal_id)
        JOIN organization_admins a ON (a.organization_id,a.principal_id)=(b.organization_id,b.principal_id)
        WHERE b.organization_id=%s AND b.issuer=%s AND b.subject=%s AND b.active AND p.active AND a.active''',
                      (organization_id, identity.issuer, identity.subject)).fetchone()
    if row is None:
        raise AdminDenied('Administrators only')
    return row[0]


def whoami(connection, *, organization_id, identity):
    with connection.transaction(), connection.cursor() as cur:
        return dict(principal_id=_admin(cur, organization_id, identity))


def _kind(issuer: str) -> str:
    if issuer.startswith('urn:ruleledger:teams:'):
        return 'teams'
    if issuer.startswith('urn:ruleledger:slack:'):
        return 'slack'
    if issuer.startswith('https://login.microsoftonline.com/'):
        return 'entra'
    if issuer == 'https://accounts.google.com':
        return 'google'
    return 'other'


def _workspace_names(cur, organization_id):
    return dict(cur.execute('SELECT id,name FROM workspaces WHERE organization_id=%s ORDER BY id', (organization_id,)).fetchall())


def people(connection, *, organization_id, identity):
    with connection.transaction(), connection.cursor() as cur:
        _admin(cur, organization_id, identity)
        rows = cur.execute('''SELECT p.id,p.active,
                (SELECT s.reason FROM principal_suspensions s WHERE s.organization_id=p.organization_id AND s.principal_id=p.id AND s.lifted_at IS NULL),
                (SELECT s.suspended_at FROM principal_suspensions s WHERE s.organization_id=p.organization_id AND s.principal_id=p.id AND s.lifted_at IS NULL),
                EXISTS (SELECT 1 FROM organization_admins a WHERE (a.organization_id,a.principal_id)=(p.organization_id,p.id) AND a.active),
                EXISTS (SELECT 1 FROM scim_users u WHERE u.organization_id=p.organization_id AND u.principal_id=p.id)
            FROM principals p WHERE p.organization_id=%s AND p.id NOT LIKE 'rl-client-%%' ORDER BY p.id LIMIT 2000''', (organization_id,)).fetchall()
        memberships = cur.execute('''SELECT principal_id,workspace_id,role,active FROM workspace_memberships WHERE organization_id=%s''',
                                  (organization_id,)).fetchall()
        bindings = cur.execute('''SELECT principal_id,issuer,subject,active FROM identity_bindings WHERE organization_id=%s''',
                               (organization_id,)).fetchall()
        from ruleledger.persistence.people import profiles
        known = profiles(cur, organization_id, [r[0] for r in rows])
        names = _workspace_names(cur, organization_id)
    out = []
    for pid, active, reason, since, admin, provisioned in rows:
        out.append(dict(principal_id=pid, name=(known.get(pid) or {}).get('name'), active=active, suspended=reason is not None, suspension_reason=reason, suspended_at=since,
                        admin=admin, provisioned=provisioned,
                        workspaces=[dict(workspace_id=w, workspace_name=names.get(w, w), role=r, active=a) for p, w, r, a in memberships if p == pid],
                        accounts=[dict(kind=_kind(i), scope=i.rsplit(':', 1)[-1] if _kind(i) in ('teams', 'slack') else None, subject=s, active=a)
                                  for p, i, s, a in bindings if p == pid]))
    return out


def suspend(connection, *, organization_id, identity, principal_id, reason, reference=None):
    from ruleledger.persistence.suspension import SuspensionRejected, suspend_person
    with connection.transaction(), connection.cursor() as cur:
        actor = _admin(cur, organization_id, identity)
        if principal_id == actor:
            raise AdminRequestRejected('You cannot suspend yourself')
        if cur.execute('SELECT 1 FROM organization_admins WHERE organization_id=%s AND principal_id=%s AND active',
                       (organization_id, principal_id)).fetchone():
            raise AdminRequestRejected('Administrators are suspended from the command line')
        try:
            return suspend_person(connection, organization_id=organization_id, principal_id=principal_id, actor=actor, reason=reason,
                                  reference=reference)
        except SuspensionRejected as exc:
            raise AdminRequestRejected(str(exc)) from None


def lift(connection, *, organization_id, identity, principal_id, reason):
    from ruleledger.persistence.suspension import SuspensionRejected, lift_suspension
    with connection.transaction(), connection.cursor() as cur:
        actor = _admin(cur, organization_id, identity)
        try:
            return lift_suspension(connection, organization_id=organization_id, principal_id=principal_id, actor=actor, reason=reason)
        except SuspensionRejected as exc:
            raise AdminRequestRejected(str(exc)) from None


def groups(connection, *, organization_id, identity):
    """Provisioned Entra groups, their member counts and the workspace roles they map to."""
    with connection.transaction(), connection.cursor() as cur:
        _admin(cur, organization_id, identity)
        found = cur.execute('''SELECT g.id,g.display_name,(SELECT count(*) FROM scim_group_members m WHERE (m.organization_id,m.group_id)=(g.organization_id,g.id))
            FROM scim_groups g WHERE g.organization_id=%s AND g.deleted_at IS NULL ORDER BY lower(g.display_name)''', (organization_id,)).fetchall()
        maps = cur.execute('''SELECT group_id,workspace_id,role FROM group_role_mappings WHERE organization_id=%s AND active''', (organization_id,)).fetchall()
        names = _workspace_names(cur, organization_id)
    return dict(workspaces=sorted(names), workspace_names=names, groups=[dict(group_id=g, name=n, members=c, mappings=[dict(workspace_id=w, role=r) for gid, w, r in maps if gid == g])
                                               for g, n, c in found])


def set_group_role(connection, *, organization_id, identity, tenant_id, workspace_id, group_name, role):
    """Map (role given) or unmap (role None) an Entra group to a workspace role; members are re-synced at once."""
    from ruleledger.persistence.provisioning import ROLE_RANK, ScimError, map_group
    with connection.transaction(), connection.cursor() as cur:
        actor = _admin(cur, organization_id, identity)
        if not tenant_id:
            raise AdminRequestRejected('Sign-in with Microsoft is not configured')
        current = cur.execute('''SELECT m.role FROM group_role_mappings m JOIN scim_groups g ON (g.organization_id,g.id)=(m.organization_id,m.group_id)
            WHERE m.organization_id=%s AND m.workspace_id=%s AND lower(g.display_name)=lower(%s) AND m.active''',
                              (organization_id, workspace_id, group_name)).fetchone()
        if role is None and current is None:
            raise AdminRequestRejected('That group is not mapped in this workspace')
        try:
            map_group(connection, organization_id=organization_id, tenant_id=tenant_id, workspace_id=workspace_id, group_name=group_name,
                      role=role or current[0], actor=actor, active=role is not None)
        except ScimError as exc:
            raise AdminRequestRejected(str(exc.detail if hasattr(exc, 'detail') else exc)) from None
    return dict(workspace_id=workspace_id, group=group_name, role=role, roles=list(ROLE_RANK))


def link_account(connection, *, organization_id, identity, kind, workspace_id, principal_id=None, tenant_id=None, object_id=None,
                 team=None, user=None, replace=False, active=True):
    """Link (or unlink, active=False) a Teams, Slack or Google account to a person, as the command line does."""
    from ruleledger.admin import AdminRejected, link_google, link_slack, link_teams, unlink_teams
    with connection.transaction(), connection.cursor() as cur:
        actor = _admin(cur, organization_id, identity)
        try:
            if kind == 'teams' and active:
                link_teams(connection, organization_id=organization_id, workspace_id=workspace_id, actor=actor, principal_id=principal_id,
                           tenant_id=tenant_id, object_id=object_id, replace=replace, admin_verified=True)
            elif kind == 'teams':
                unlink_teams(connection, organization_id=organization_id, workspace_id=workspace_id, actor=actor, tenant_id=tenant_id,
                             object_id=object_id, admin_verified=True)
            elif kind == 'slack':
                link_slack(connection, organization_id=organization_id, workspace_id=workspace_id, actor=actor, principal_id=principal_id,
                           team=team, user=user, replace=replace, active=active, admin_verified=True)
            elif kind == 'google':
                link_google(connection, organization_id=organization_id, workspace_id=workspace_id, actor=actor, principal_id=principal_id,
                            account=user, replace=replace, active=active, admin_verified=True)
            else:
                raise AdminRequestRejected('Unknown account kind')
        except AdminRejected as exc:
            raise AdminRequestRejected(str(exc).replace('pass --replace to move it', 'choose to move it')) from None
    return dict(kind=kind, active=active)


def retention(connection, *, organization_id, identity):
    with connection.transaction(), connection.cursor() as cur:
        _admin(cur, organization_id, identity)
        row = cur.execute('''SELECT answer_days,notification_days,rejected_upload_days,set_by,set_at FROM retention_policies
            WHERE organization_id=%s''', (organization_id,)).fetchone()
        if row is None:
            return None
        from ruleledger.persistence.people import profiles
        name = (profiles(cur, organization_id, [row[3]]).get(row[3]) or {}).get('name')
    return dict(zip(('answer_days', 'notification_days', 'rejected_upload_days', 'set_by', 'set_at'), row), set_by_name=name)


def set_retention(connection, *, organization_id, identity, answer_days, notification_days, rejected_upload_days):
    from ruleledger.persistence import erasure
    for value, low in ((answer_days, 30), (notification_days, 30), (rejected_upload_days, 7)):
        if type(value) is not int or not low <= value <= 3650:
            raise AdminRequestRejected('Keep answers and notifications 30 to 3650 days, rejected uploads 7 to 3650')
    with connection.transaction(), connection.cursor() as cur:
        actor = _admin(cur, organization_id, identity)
        erasure.set_retention(connection, organization_id=organization_id, answer_days=answer_days, notification_days=notification_days,
                              rejected_upload_days=rejected_upload_days, actor=actor)
    return retention(connection, organization_id=organization_id, identity=identity)


def _provider_name(provider):
    from ruleledger.persistence.connections import KINDS
    return KINDS.get(provider, provider)


def source_retention(connection, *, organization_id, identity):
    """Each connection and forwarding address with its retention rule; the default keeps everything."""
    with connection.transaction(), connection.cursor() as cur:
        _admin(cur, organization_id, identity)
        rules = {(k, t): (d, by, at) for k, t, d, by, at in cur.execute(
            'SELECT kind,target_id,unused_days,set_by,set_at FROM source_retention_rules WHERE organization_id=%s', (organization_id,)).fetchall()}
        rows = [('connection', i, w, label or _provider_name(provider), _provider_name(provider), status != 'disconnected')
                for i, w, provider, status, label in cur.execute('''SELECT c.id,c.workspace_id,c.provider,c.status,q.label FROM connector_connections c
                    LEFT JOIN connector_activations a ON (a.organization_id,a.connection_id)=(c.organization_id,c.id)
                    LEFT JOIN connector_onboarding_requests q ON (q.organization_id,q.workspace_id,q.id)=(a.organization_id,a.workspace_id,a.request_id)
                    WHERE c.organization_id=%s ORDER BY c.workspace_id,q.label,c.id''', (organization_id,)).fetchall()]
        rows += [('forwarding_address', i, w, label, 'Forwarding address', disabled is None)
                 for i, w, label, disabled in cur.execute('''SELECT id,workspace_id,label,disabled_at FROM inbound_addresses
                    WHERE organization_id=%s ORDER BY workspace_id,label,id''', (organization_id,)).fetchall()]
        from ruleledger.persistence.people import profiles
        known = profiles(cur, organization_id, sorted({r[1] for r in rules.values()}))
        names = _workspace_names(cur, organization_id)
    out = []
    for kind, target, workspace, label, what, live in rows:
        days, by, at = rules.get((kind, target), (None, None, None))
        out.append(dict(kind=kind, target_id=target, workspace_id=workspace, workspace_name=names.get(workspace, workspace), label=label,
                        source_kind=what, active=live,
                        unused_days=days, set_by=by, set_by_name=(known.get(by) or {}).get('name') if by else None, set_at=at))
    return out


def set_source_retention(connection, *, organization_id, identity, kind, target_id, unused_days):
    if kind not in ('connection', 'forwarding_address'):
        raise AdminRequestRejected('Unknown kind of source')
    if unused_days is not None and (type(unused_days) is not int or not 30 <= unused_days <= 3650):
        raise AdminRequestRejected('Keep unused items 30 to 3650 days, or keep everything')
    with connection.transaction(), connection.cursor() as cur:
        actor = _admin(cur, organization_id, identity)
        exists = cur.execute('SELECT 1 FROM connector_connections WHERE organization_id=%s AND id=%s' if kind == 'connection'
                             else 'SELECT 1 FROM inbound_addresses WHERE organization_id=%s AND id=%s', (organization_id, target_id)).fetchone()
        if exists is None:
            raise AdminRequestRejected('No such connection or address')
        cur.execute('''INSERT INTO source_retention_rules (organization_id,kind,target_id,unused_days,set_by) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (organization_id,kind,target_id) DO UPDATE SET unused_days=EXCLUDED.unused_days,set_by=EXCLUDED.set_by,set_at=clock_timestamp()''',
                    (organization_id, kind, target_id, unused_days, actor))
        cur.execute('''INSERT INTO identity_audit (organization_id,id,actor,action,subject_type,subject_id,details)
            VALUES (%s,%s,%s,'source_retention_set',%s,%s,%s::jsonb)''',
                    (organization_id, str(uuid4()), actor, kind, target_id, json.dumps({'unused_days': unused_days})))
    return source_retention(connection, organization_id=organization_id, identity=identity)


def operations(connection, *, organization_id, identity):
    """Queue depths, failures, index backlog and model spend: counts only."""
    from ruleledger.persistence.ops_metrics import snapshot
    with connection.transaction(), connection.cursor() as cur:
        _admin(cur, organization_id, identity)
    return snapshot(connection, organization_id)


def ai_processing(connection, *, organization_id, identity, days=30):
    """Each AI step's models in the last `days` days with call counts, provider and processing location.

    Read from metered calls (stage, model ID, time, status), so it shows what actually ran, including both providers
    for a while after a switch. No prompt, answer or document text is read.
    """
    from ruleledger.ai.location import where
    with connection.transaction(), connection.cursor() as cur:
        _admin(cur, organization_id, identity)
        rows = cur.execute('''SELECT stage,model_id,count(*),count(*) FILTER (WHERE status IN ('uncertain','overrun')),max(created_at)
            FROM inference_usage WHERE organization_id=%s AND created_at>clock_timestamp()-make_interval(days=>%s)
            GROUP BY stage,model_id ORDER BY stage,max(created_at) DESC''', (organization_id, days)).fetchall()
    return dict(days=days, models=[dict(stage=s, model_id=m, calls=n, failed=f, last_used_at=at, **where(m)) for s, m, n, f, at in rows])


# --- people from Microsoft Entra (directory sync, M37)

def directory_status(connection, *, organization_id, identity, configured):
    from ruleledger.persistence.directory_sync import status
    with connection.transaction(), connection.cursor() as cur:
        _admin(cur, organization_id, identity)
        return {'configured': configured, **status(cur, organization_id)}


def directory_people(connection, *, organization_id, identity, text=None, department=None, offset=0):
    from ruleledger.persistence.directory_sync import list_people
    if text is not None and len(text) > 100 or department is not None and len(department) > 128 or not 0 <= offset <= 100000:
        raise AdminRequestRejected('Search text up to 100 characters, department up to 128')
    with connection.transaction(), connection.cursor() as cur:
        _admin(cur, organization_id, identity)
        return list_people(cur, organization_id, text=(text or '').strip() or None, department=department, offset=offset)


def track_group(connection, *, organization_id, identity, entra_group_id, display_name, active):
    """Bring an Entra group in (its members are read on every sync) or stop reading it."""
    from uuid import UUID
    try:
        entra_group_id = str(UUID(entra_group_id))
    except (ValueError, TypeError, AttributeError):
        raise AdminRequestRejected('That is not an Entra group ID') from None
    name = ' '.join(str(display_name or '').split())[:256]
    if not name:
        raise AdminRequestRejected('The group needs a name')
    from ruleledger.persistence.provisioning import audit
    with connection.transaction(), connection.cursor() as cur:
        actor = _admin(cur, organization_id, identity)
        if active and cur.execute('SELECT count(*) FROM directory_groups WHERE organization_id=%s AND active', (organization_id,)).fetchone()[0] >= 200:
            raise AdminRequestRejected('Up to 200 groups can be brought in')
        cur.execute('''INSERT INTO directory_groups (organization_id,entra_group_id,display_name,active,set_by) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (organization_id,entra_group_id) DO UPDATE SET display_name=EXCLUDED.display_name,active=EXCLUDED.active,
            set_by=EXCLUDED.set_by,set_at=clock_timestamp()''', (organization_id, entra_group_id, name, active, actor))
        audit(cur, organization_id, actor=actor, action='directory_group_added' if active else 'directory_group_removed',
              subject_type='directory_group', subject_id=entra_group_id)
    return {'entra_group_id': entra_group_id, 'name': name, 'active': active}
