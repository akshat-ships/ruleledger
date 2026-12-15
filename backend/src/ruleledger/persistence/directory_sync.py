"""Directory sync (M37, ADR-113): people, departments, managers and chosen groups copied from Microsoft Entra.

Ruleledger reads the tenant with its own application token (`ingestion.entra_directory`) and writes the same
records SCIM provisioning writes (`persistence.provisioning`), so everything that follows from a person (sign-in
bindings, contacts, workspace roles from group mappings, suspension, erasure) has one implementation. Entra is the
only source: department, job title and manager are copied on every sync and never edited here.

Rules:
- A person SCIM already manages is left to SCIM; the two never fight over one record.
- The first owner, set up at deployment with a bare Entra sign-in binding, keeps their principal: the sync attaches
  the directory record to it instead of creating a second person.
- People who leave the directory, or whose account is disabled, lose access at the next sync; nothing is deleted.
- Microsoft is read before any database transaction opens; the changes are applied in one transaction, so a sync
  either lands completely or not at all. Every run is recorded with counts and, on failure, a fixed reason.
"""

from __future__ import annotations

from uuid import uuid4

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.entra_directory import DirectoryUnavailable
from ruleledger.persistence.provisioning import ENTRA_ISSUER, _new_principal_id, _set_members, audit, sync_user

ACTOR = 'directory'
FIELDS = ('user_name', 'display_name', 'given_name', 'family_name', 'email', 'department', 'job_title', 'active')


class SyncBusy(RuntimeError):
    pass


def _finish(connection, organization_id, run_id, *, error=None, counts=None):
    counts = counts or {}
    with connection.transaction(), connection.cursor() as cur:
        cur.execute('''UPDATE directory_sync_runs SET status=%s,error=%s,finished_at=clock_timestamp(),users_seen=%s,users_added=%s,
            users_updated=%s,users_retired=%s,groups_synced=%s WHERE organization_id=%s AND id=%s''',
                    ('failed' if error else 'succeeded', error, counts.get('seen', 0), counts.get('added', 0), counts.get('updated', 0),
                     counts.get('retired', 0), counts.get('groups', 0), organization_id, run_id))


def sync_directory(connection, *, organization_id, tenant_id, directory, trigger, actor=ACTOR):
    """Run one sync. Returns the run's counts; raises DirectoryUnavailable (recorded) when Microsoft cannot be read."""
    if trigger not in ('schedule', 'admin'):
        raise ValueError('Unknown sync trigger')
    run_id = str(uuid4())
    with connection.transaction(), connection.cursor() as cur:
        if cur.execute('''SELECT 1 FROM directory_sync_runs WHERE organization_id=%s AND status='running'
                AND started_at > clock_timestamp() - interval '15 minutes' ''', (organization_id,)).fetchone():
            raise SyncBusy('A sync is already running')
        cur.execute('INSERT INTO directory_sync_runs (organization_id,id,trigger,actor) VALUES (%s,%s,%s,%s)',
                    (organization_id, run_id, trigger, actor[:200]))
        tracked = cur.execute('SELECT entra_group_id FROM directory_groups WHERE organization_id=%s AND active ORDER BY entra_group_id',
                              (organization_id,)).fetchall()
    try:
        users = directory.users()
        if not users:
            raise DirectoryUnavailable('Microsoft listed nobody in the directory; nothing was changed')
        groups = {}
        for (group_id,) in tracked:
            groups[group_id] = (directory.group(group_id)['name'], directory.group_members(group_id))
        with connection.transaction(), connection.cursor() as cur:
            if not cur.execute("SELECT pg_try_advisory_xact_lock(hashtext('ruleledger-directory:' || %s))", (organization_id,)).fetchone()[0]:
                raise SyncBusy('Another sync is applying changes')
            counts = _apply(cur, organization_id, tenant_id, users, groups, actor)
            audit(cur, organization_id, actor=actor, action='directory_synced', subject_type='directory_sync', subject_id=run_id, **counts)
    except DirectoryUnavailable as exc:
        _finish(connection, organization_id, run_id, error=str(exc)[:300])
        raise
    except SyncBusy as exc:
        _finish(connection, organization_id, run_id, error=str(exc))
        raise
    except ConnectorRejected:
        _finish(connection, organization_id, run_id, error='Microsoft sent something the sync could not use')
        raise
    except Exception:
        _finish(connection, organization_id, run_id, error='The sync stopped unexpectedly; nothing was changed')
        raise
    _finish(connection, organization_id, run_id, counts=counts)
    return {'run_id': run_id, **counts}


def _apply(cur, organization_id, tenant_id, users, groups, actor):
    issuer = ENTRA_ISSUER.format(tenant_id)
    rows = cur.execute('''SELECT id,principal_id,external_id,source,deleted_at IS NOT NULL,user_name,display_name,given_name,family_name,email,
            department,job_title,active,manager_user_id FROM scim_users WHERE organization_id=%s AND external_id IS NOT NULL
        ORDER BY deleted_at NULLS FIRST, updated_at DESC FOR UPDATE''', (organization_id,)).fetchall()
    by_oid = {}
    for row in rows:
        by_oid.setdefault(row[2], row)  # a live record first, else the most recent retired one
    changed, seen, oid_to_user = set(), [], {}
    counts = {'seen': 0, 'added': 0, 'updated': 0, 'retired': 0, 'groups': 0, 'skipped': 0}
    for person in users:
        counts['seen'] += 1
        fields = {'user_name': person.user_name, 'display_name': person.display_name, 'given_name': person.given_name,
                  'family_name': person.family_name, 'email': person.email, 'department': person.department, 'job_title': person.job_title,
                  'active': person.enabled}
        row = by_oid.get(person.object_id)
        if row is not None and row[3] == 'scim' and not row[4]:
            oid_to_user[person.object_id] = row[0]  # SCIM manages this person; still usable for group membership and managers
            counts['skipped'] += 1
            continue
        if cur.execute('''SELECT 1 FROM scim_users WHERE organization_id=%s AND lower(user_name)=lower(%s) AND deleted_at IS NULL
                AND external_id IS DISTINCT FROM %s''', (organization_id, person.user_name, person.object_id)).fetchone():
            counts['skipped'] += 1  # another live record holds this sign-in name; left for an administrator to resolve
            continue
        if row is None:
            user_id = str(uuid4())
            bound = cur.execute('''SELECT b.principal_id FROM identity_bindings b WHERE b.organization_id=%s AND b.issuer=%s AND b.subject=%s
                AND NOT EXISTS (SELECT 1 FROM scim_users u WHERE u.organization_id=b.organization_id AND u.principal_id=b.principal_id)''',
                                (organization_id, issuer, person.object_id)).fetchone()
            if bound:
                principal = bound[0]  # the deployment's first owner, or a person linked by hand: keep their history
            else:
                principal = _new_principal_id(cur, organization_id, person.user_name)
                cur.execute('INSERT INTO principals (organization_id,id,active) VALUES (%s,%s,%s)', (organization_id, principal, person.enabled))
            cur.execute('''INSERT INTO scim_users (organization_id,id,principal_id,user_name,external_id,display_name,given_name,family_name,email,
                department,job_title,active,source,synced_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'directory',clock_timestamp())''',
                        (organization_id, user_id, principal, person.user_name, person.object_id, *(fields[k] for k in FIELDS[1:])))
            audit(cur, organization_id, actor=actor, action='user_created', subject_type='scim_user', subject_id=user_id, source='directory',
                  active=person.enabled)
            counts['added'] += 1
            changed.add(user_id)
        else:
            user_id = row[0]
            current = dict(zip(FIELDS, row[5:13]))
            if row[4] or row[3] != 'directory' or current != fields:
                cur.execute('''UPDATE scim_users SET user_name=%s,display_name=%s,given_name=%s,family_name=%s,email=%s,department=%s,job_title=%s,
                    active=%s,source='directory',deleted_at=NULL,version=version+1,updated_at=clock_timestamp()
                    WHERE organization_id=%s AND id=%s''', (*(fields[k] for k in FIELDS), organization_id, user_id))
                if row[4]:
                    audit(cur, organization_id, actor=actor, action='user_restored', subject_type='scim_user', subject_id=user_id, source='directory')
                elif current['active'] != fields['active'] or current['email'] != fields['email']:
                    audit(cur, organization_id, actor=actor, action='user_updated', subject_type='scim_user', subject_id=user_id,
                          changed=sorted(k for k in FIELDS if current[k] != fields[k]), active=fields['active'])
                counts['updated'] += 1
                changed.add(user_id)
        oid_to_user[person.object_id] = user_id
        seen.append(user_id)
    if seen:
        cur.execute('UPDATE scim_users SET synced_at=clock_timestamp() WHERE organization_id=%s AND id=ANY(%s)', (organization_id, seen))

    # People no longer in the directory: retired, never deleted. A sync that would remove most people at once is far
    # more likely a permission or tenant mistake than a real departure, so it stops instead.
    known = cur.execute("SELECT count(*) FROM scim_users WHERE organization_id=%s AND source='directory' AND deleted_at IS NULL",
                        (organization_id,)).fetchone()[0]
    leaving = cur.execute("""SELECT count(*) FROM scim_users WHERE organization_id=%s AND source='directory' AND deleted_at IS NULL
        AND NOT (id=ANY(%s))""", (organization_id, seen)).fetchone()[0]
    if leaving > 10 and leaving * 2 > known:
        raise DirectoryUnavailable(f'This sync would remove {leaving} of {known} people; nothing was changed. Check the app is reading the right tenant')
    gone = cur.execute('''UPDATE scim_users SET active=false,deleted_at=clock_timestamp(),version=version+1,updated_at=clock_timestamp()
        WHERE organization_id=%s AND source='directory' AND deleted_at IS NULL AND NOT (id=ANY(%s)) RETURNING id''',
                       (organization_id, seen)).fetchall()
    for (user_id,) in gone:
        cur.execute('DELETE FROM scim_group_members WHERE organization_id=%s AND user_id=%s', (organization_id, user_id))
        audit(cur, organization_id, actor=actor, action='user_deleted', subject_type='scim_user', subject_id=user_id, source='directory')
        changed.add(user_id)
    counts['retired'] = len(gone)

    # Managers, once every person has a record.
    managers = {oid_to_user[p.object_id]: oid_to_user.get(p.manager_id) for p in users if p.object_id in oid_to_user}
    current_managers = dict(cur.execute('SELECT id,manager_user_id FROM scim_users WHERE organization_id=%s AND id=ANY(%s)',
                                        (organization_id, list(managers))).fetchall())
    for user_id, manager in managers.items():
        if user_id in seen and current_managers.get(user_id) != manager:
            cur.execute('UPDATE scim_users SET manager_user_id=%s WHERE organization_id=%s AND id=%s', (manager, organization_id, user_id))
            if user_id not in changed:
                counts['updated'] += 1
    cur.execute('''UPDATE scim_users SET manager_user_id=NULL WHERE organization_id=%s AND manager_user_id IS NOT NULL
        AND manager_user_id IN (SELECT id FROM scim_users WHERE organization_id=%s AND deleted_at IS NOT NULL)''', (organization_id, organization_id))

    # Chosen groups: name and current members; groups no longer chosen are retired.
    live = {}
    for group_id, (name, member_oids) in groups.items():
        row = cur.execute("SELECT id,display_name FROM scim_groups WHERE organization_id=%s AND source='directory' AND external_id=%s FOR UPDATE",
                          (organization_id, group_id)).fetchone()
        clash = cur.execute('''SELECT 1 FROM scim_groups WHERE organization_id=%s AND lower(display_name)=lower(%s) AND deleted_at IS NULL
            AND NOT (source='directory' AND external_id=%s)''', (organization_id, name, group_id)).fetchone()
        shown = f'{name} (directory)'[:256] if clash else name
        if row is None:
            scim_group = str(uuid4())
            cur.execute("INSERT INTO scim_groups (organization_id,id,display_name,external_id,source) VALUES (%s,%s,%s,%s,'directory')",
                        (organization_id, scim_group, shown, group_id))
            audit(cur, organization_id, actor=actor, action='group_created', subject_type='scim_group', subject_id=scim_group, source='directory')
        else:
            scim_group = row[0]
            cur.execute('''UPDATE scim_groups SET display_name=%s,deleted_at=NULL,version=version+1,updated_at=clock_timestamp()
                WHERE organization_id=%s AND id=%s AND (display_name<>%s OR deleted_at IS NOT NULL)''', (shown, organization_id, scim_group, shown))
        members = {oid_to_user[o] for o in member_oids if o in oid_to_user}
        members = {u for (u,) in cur.execute('SELECT id FROM scim_users WHERE organization_id=%s AND id=ANY(%s) AND deleted_at IS NULL',
                                              (organization_id, list(members))).fetchall()}
        changed |= _set_members(cur, organization_id, scim_group, replace=members)
        live[scim_group] = True
        counts['groups'] += 1
    for (scim_group,) in cur.execute("SELECT id FROM scim_groups WHERE organization_id=%s AND source='directory' AND deleted_at IS NULL",
                                     (organization_id,)).fetchall():
        if scim_group not in live:
            changed |= _set_members(cur, organization_id, scim_group, replace=[])
            cur.execute('UPDATE scim_groups SET deleted_at=clock_timestamp(),version=version+1 WHERE organization_id=%s AND id=%s', (organization_id, scim_group))
            audit(cur, organization_id, actor=actor, action='group_deleted', subject_type='scim_group', subject_id=scim_group, source='directory')

    # What follows from each changed person: sign-in bindings, contacts, workspace roles.
    for user_id in sorted(changed):
        sync_user(cur, organization_id, user_id, tenant_id=tenant_id, actor=actor)
    counts.pop('skipped')
    return counts


# --- what administrators read

def status(cur, organization_id):
    runs = cur.execute('''SELECT id,trigger,actor,started_at,finished_at,status,users_seen,users_added,users_updated,users_retired,groups_synced,error
        FROM directory_sync_runs WHERE organization_id=%s ORDER BY started_at DESC LIMIT 5''', (organization_id,)).fetchall()
    keys = ('run_id', 'trigger', 'actor', 'started_at', 'finished_at', 'status', 'users_seen', 'users_added', 'users_updated', 'users_retired',
            'groups_synced', 'error')
    people, active, no_department, no_manager, no_email = cur.execute('''SELECT count(*),count(*) FILTER (WHERE u.active),
        count(*) FILTER (WHERE u.active AND u.department IS NULL),count(*) FILTER (WHERE u.active AND u.manager_user_id IS NULL),
        count(*) FILTER (WHERE u.active AND u.email IS NULL)
        FROM scim_users u WHERE u.organization_id=%s AND u.source='directory' AND u.deleted_at IS NULL''', (organization_id,)).fetchone()
    departments = cur.execute('''SELECT u.department,count(*) FROM scim_users u
        WHERE u.organization_id=%s AND u.source='directory' AND u.deleted_at IS NULL AND u.active AND u.department IS NOT NULL
        GROUP BY u.department ORDER BY lower(u.department) LIMIT 500''', (organization_id,)).fetchall()
    groups = cur.execute('''SELECT d.entra_group_id,d.display_name,
            (SELECT count(*) FROM scim_groups g JOIN scim_group_members m ON (m.organization_id,m.group_id)=(g.organization_id,g.id)
             WHERE g.organization_id=d.organization_id AND g.source='directory' AND g.external_id=d.entra_group_id AND g.deleted_at IS NULL),
            (SELECT g.display_name FROM scim_groups g WHERE g.organization_id=d.organization_id AND g.source='directory'
             AND g.external_id=d.entra_group_id AND g.deleted_at IS NULL)
        FROM directory_groups d WHERE d.organization_id=%s AND d.active ORDER BY lower(d.display_name)''', (organization_id,)).fetchall()
    return {'runs': [dict(zip(keys, r)) for r in runs],
            'people': people, 'active': active,
            'health': {'no_department': no_department, 'no_manager': no_manager, 'no_email': no_email},
            'departments': [{'name': n, 'people': c} for n, c in departments],
            'groups': [{'entra_group_id': g, 'name': n, 'members': c, 'synced_as': s} for g, n, c, s in groups]}


# Fixed statements for every filter: a filter that is not given is NULL and matches everyone.
_PEOPLE_COUNT = '''SELECT count(*) FROM scim_users u WHERE u.organization_id=%(org)s AND u.deleted_at IS NULL
    AND (%(like)s::text IS NULL OR u.display_name ILIKE %(like)s OR u.email ILIKE %(like)s OR u.user_name ILIKE %(like)s OR u.job_title ILIKE %(like)s)
    AND (NOT %(no_department)s OR u.department IS NULL)
    AND (%(department)s::text IS NULL OR lower(u.department)=lower(%(department)s))'''
_PEOPLE_PAGE = '''SELECT u.principal_id,coalesce(u.display_name,u.user_name),u.email,u.department,u.job_title,u.active,u.source,
        coalesce(m.display_name,m.user_name)
    FROM scim_users u LEFT JOIN scim_users m ON (m.organization_id,m.id)=(u.organization_id,u.manager_user_id)
    WHERE u.organization_id=%(org)s AND u.deleted_at IS NULL
    AND (%(like)s::text IS NULL OR u.display_name ILIKE %(like)s OR u.email ILIKE %(like)s OR u.user_name ILIKE %(like)s OR u.job_title ILIKE %(like)s)
    AND (NOT %(no_department)s OR u.department IS NULL)
    AND (%(department)s::text IS NULL OR lower(u.department)=lower(%(department)s))
    ORDER BY lower(coalesce(u.display_name,u.user_name)),u.id OFFSET %(offset)s LIMIT %(limit)s'''


def list_people(cur, organization_id, *, text=None, department=None, limit=50, offset=0):
    """Directory people for administrators, filtered by name, email or department; one page at a time.
    `department=''` means people without a department."""
    like = None if not text else '%' + text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
    params = {'org': organization_id, 'like': like, 'no_department': department == '', 'department': department or None,
              'offset': offset, 'limit': limit}
    total = cur.execute(_PEOPLE_COUNT, params).fetchone()[0]
    rows = cur.execute(_PEOPLE_PAGE, params).fetchall()
    keys = ('principal_id', 'name', 'email', 'department', 'job_title', 'active', 'source', 'manager')
    return {'total': total, 'people': [dict(zip(keys, r)) for r in rows]}
