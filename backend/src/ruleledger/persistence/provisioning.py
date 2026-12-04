"""People and groups provisioned from Microsoft Entra ID over SCIM, and the access that follows from them.

Entra is the source of truth for who works here. For every provisioned user, Ruleledger keeps:
- a principal, active only while the user is active and not deleted;
- identity bindings for the user's Entra object ID (`externalId`): the Entra sign-in issuer and the Teams
  bot issuer, so the web app, Teams and the agent API all resolve to the same person;
- email and Teams contacts for notifications;
- workspace memberships derived from Entra groups through administrator-set role mappings (the highest
  mapped role wins). Workspaces without any mapping keep manually managed memberships.

Deactivating or deleting a user in Entra stops all access at the next request: every read checks the
principal, binding and membership. Nothing is hard-deleted; deleted users and groups are retired.
"""

from __future__ import annotations

import json
import re
from uuid import UUID, uuid4

ROLE_RANK = {'employee': 1, 'reviewer': 2, 'owner': 3}
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})+")
TEAMS_ISSUER = 'urn:ruleledger:teams:{}'
ENTRA_ISSUER = 'https://login.microsoftonline.com/{}/v2.0'
ACTOR = 'scim'


class ScimError(ValueError):
    def __init__(self, status: int, detail: str, scim_type: str | None = None):
        super().__init__(detail)
        self.status, self.detail, self.scim_type = status, detail, scim_type


def audit(cur, organization_id, *, actor, action, subject_type, subject_id, **details):
    cur.execute('''INSERT INTO identity_audit (organization_id,id,actor,action,subject_type,subject_id,details)
        VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb)''', (organization_id, str(uuid4()), actor, action, subject_type, str(subject_id)[:300],
                                                   json.dumps(details, default=str, sort_keys=True)))


def _guid(value):
    if value is None:
        return None
    try:
        return str(UUID(str(value)))
    except ValueError:
        raise ScimError(400, 'externalId must be the Entra object ID (a GUID)', 'invalidValue') from None


def _text(value, limit, name, required=False):
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ScimError(400, f'{name} is missing or too long', 'invalidValue')
    return value.strip()


def _bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in ('true', 'false'):
        return value.lower() == 'true'  # Entra sends "True"/"False" as strings in some PATCH operations
    raise ScimError(400, 'active must be true or false', 'invalidValue')


def _new_principal_id(cur, organization_id, user_name):
    """Readable and stable: the part of the user name before @, made unique. It never changes afterwards."""
    base = re.sub(r'[^a-z0-9._-]+', '-', user_name.split('@')[0].lower()).strip('-.')[:40] or 'user'
    candidate, n = base, 1
    while cur.execute('SELECT 1 FROM principals WHERE organization_id=%s AND id=%s', (organization_id, candidate)).fetchone():
        n += 1
        candidate = f'{base}-{n}'
    return candidate


# --- the access that follows from a user

def _issuers(tenant_id):
    return (ENTRA_ISSUER.format(tenant_id), TEAMS_ISSUER.format(tenant_id)) if tenant_id else ()


def sync_user(cur, organization_id, user_id, *, tenant_id, actor=ACTOR):
    cur.execute('''SELECT principal_id,external_id,email,active AND deleted_at IS NULL FROM scim_users
        WHERE organization_id=%s AND id=%s FOR UPDATE''', (organization_id, user_id))
    principal, external_id, email, live = cur.fetchone()
    # A suspended person stays inactive whatever Entra says, until the suspension is lifted (persistence/suspension.py).
    live = live and cur.execute('''SELECT 1 FROM principal_suspensions WHERE organization_id=%s AND principal_id=%s AND lifted_at IS NULL''',
                                (organization_id, principal)).fetchone() is None
    cur.execute('UPDATE principals SET active=%s WHERE organization_id=%s AND id=%s AND active<>%s', (live, organization_id, principal, live))
    # Bindings: this user's object ID under each issuer; anything else bound to this principal by SCIM is retired.
    issuers = _issuers(tenant_id)
    for issuer in issuers:
        if external_id is None:
            continue
        row = cur.execute('SELECT principal_id FROM identity_bindings WHERE organization_id=%s AND issuer=%s AND subject=%s FOR UPDATE',
                          (organization_id, issuer, external_id)).fetchone()
        if row and row[0] != principal:
            audit(cur, organization_id, actor=actor, action='identity_binding_moved', subject_type='principal', subject_id=principal,
                  issuer=issuer, previous_principal=row[0])
        cur.execute('''INSERT INTO identity_bindings (organization_id,issuer,subject,principal_id,active) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (organization_id,issuer,subject) DO UPDATE SET principal_id=EXCLUDED.principal_id,active=EXCLUDED.active''',
                    (organization_id, issuer, external_id, principal, live))
    if issuers:
        cur.execute('''UPDATE identity_bindings SET active=false WHERE organization_id=%s AND principal_id=%s AND issuer = ANY(%s)
            AND subject IS DISTINCT FROM %s AND active''', (organization_id, principal, list(issuers), external_id))
    # Contacts for notifications.
    contacts = {'email': email if email and EMAIL.fullmatch(email) else None, 'teams': external_id}
    for channel, address in contacts.items():
        if address:
            cur.execute('''INSERT INTO principal_contacts (organization_id,principal_id,channel,address,active,set_by) VALUES (%s,%s,%s,%s,true,%s)
                ON CONFLICT (organization_id,principal_id,channel) DO UPDATE SET address=EXCLUDED.address,active=true,set_by=EXCLUDED.set_by,
                set_at=clock_timestamp() WHERE principal_contacts.address<>EXCLUDED.address OR NOT principal_contacts.active''',
                        (organization_id, principal, channel, address, principal))
        else:
            cur.execute('UPDATE principal_contacts SET active=false WHERE organization_id=%s AND principal_id=%s AND channel=%s AND active',
                        (organization_id, principal, channel))
    # Memberships in workspaces whose roles come from groups.
    cur.execute('''SELECT m.workspace_id,max(CASE m.role WHEN 'owner' THEN 3 WHEN 'reviewer' THEN 2 ELSE 1 END) FILTER (
            WHERE m.active AND gm.user_id IS NOT NULL AND g.deleted_at IS NULL)
        FROM group_role_mappings m JOIN scim_groups g ON (g.organization_id,g.id)=(m.organization_id,m.group_id)
        LEFT JOIN scim_group_members gm ON (gm.organization_id,gm.group_id,gm.user_id)=(m.organization_id,m.group_id,%s)
        WHERE m.organization_id=%s GROUP BY m.workspace_id''', (user_id, organization_id))
    by_rank = {v: k for k, v in ROLE_RANK.items()}
    for workspace_id, rank in cur.fetchall():
        current = cur.execute('SELECT role,active FROM workspace_memberships WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s FOR UPDATE',
                              (organization_id, workspace_id, principal)).fetchone()
        if rank and live:
            role = by_rank[rank]
            if current != (role, True):
                cur.execute('''INSERT INTO workspace_memberships (organization_id,workspace_id,principal_id,role,active) VALUES (%s,%s,%s,%s,true)
                    ON CONFLICT (organization_id,workspace_id,principal_id) DO UPDATE SET role=EXCLUDED.role,active=true''',
                            (organization_id, workspace_id, principal, role))
                audit(cur, organization_id, actor=actor, action='membership_granted', subject_type='principal', subject_id=principal,
                      workspace_id=workspace_id, role=role, previous=current[0] if current and current[1] else None)
        elif current and current[1]:
            cur.execute('UPDATE workspace_memberships SET active=false WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s',
                        (organization_id, workspace_id, principal))
            audit(cur, organization_id, actor=actor, action='membership_removed', subject_type='principal', subject_id=principal,
                  workspace_id=workspace_id, previous=current[0])


def _sync_group_members(cur, organization_id, group_id, tenant_id, extra=(), actor=ACTOR):
    members = [r[0] for r in cur.execute('SELECT user_id FROM scim_group_members WHERE organization_id=%s AND group_id=%s',
                                         (organization_id, group_id)).fetchall()]
    for user_id in sorted(set(members) | set(extra)):
        sync_user(cur, organization_id, user_id, tenant_id=tenant_id, actor=actor)


# --- users

_USER_COLUMNS = 'id,principal_id,user_name,external_id,display_name,given_name,family_name,email,active,version,created_at,updated_at'


def _user_row(cur, organization_id, user_id, *, lock=False):
    row = cur.execute(f'SELECT {_USER_COLUMNS} FROM scim_users WHERE organization_id=%s AND id=%s AND deleted_at IS NULL' + (' FOR UPDATE' if lock else ''),
                      (organization_id, user_id)).fetchone()
    if row is None:
        raise ScimError(404, 'User not found')
    return dict(zip(_USER_COLUMNS.split(','), row))


def _user_fields(body: dict) -> dict:
    """The attributes Ruleledger keeps, from a SCIM User resource. Unknown attributes are ignored."""
    name = body.get('name') if isinstance(body.get('name'), dict) else {}
    emails = body.get('emails') if isinstance(body.get('emails'), list) else []
    primary = next((e for e in emails if isinstance(e, dict) and e.get('primary') in (True, 'true', 'True')), None) or \
        next((e for e in emails if isinstance(e, dict)), None)
    return {'user_name': _text(body.get('userName'), 256, 'userName', required=True),
            'external_id': _guid(body.get('externalId')),
            'display_name': _text(body.get('displayName'), 256, 'displayName'),
            'given_name': _text(name.get('givenName'), 128, 'name.givenName'),
            'family_name': _text(name.get('familyName'), 128, 'name.familyName'),
            'email': _text(primary.get('value'), 320, 'emails.value') if primary else None,
            'active': _bool(body['active']) if 'active' in body else True}


def _conflicts(cur, organization_id, fields, user_id=None):
    if cur.execute('SELECT 1 FROM scim_users WHERE organization_id=%s AND lower(user_name)=lower(%s) AND deleted_at IS NULL AND id IS DISTINCT FROM %s',
                   (organization_id, fields['user_name'], user_id)).fetchone():
        raise ScimError(409, 'userName is already in use', 'uniqueness')
    if fields.get('external_id') and cur.execute('''SELECT 1 FROM scim_users WHERE organization_id=%s AND external_id=%s AND deleted_at IS NULL
            AND id IS DISTINCT FROM %s''', (organization_id, fields['external_id'], user_id)).fetchone():
        raise ScimError(409, 'externalId is already in use', 'uniqueness')


def create_user(connection, *, organization_id, tenant_id, body):
    fields = _user_fields(body)
    with connection.transaction(), connection.cursor() as cur:
        _conflicts(cur, organization_id, fields)
        # Entra re-creates a user it deleted: revive the same record so the person keeps their history.
        revived = cur.execute('''SELECT id FROM scim_users WHERE organization_id=%s AND deleted_at IS NOT NULL
            AND ((%s::text IS NOT NULL AND external_id=%s) OR lower(user_name)=lower(%s)) ORDER BY deleted_at DESC LIMIT 1 FOR UPDATE''',
                              (organization_id, fields['external_id'], fields['external_id'], fields['user_name'])).fetchone()
        if revived:
            user_id = revived[0]
            cur.execute('''UPDATE scim_users SET user_name=%s,external_id=%s,display_name=%s,given_name=%s,family_name=%s,email=%s,active=%s,
                version=version+1,updated_at=clock_timestamp(),deleted_at=NULL WHERE organization_id=%s AND id=%s''',
                        (*(fields[k] for k in ('user_name', 'external_id', 'display_name', 'given_name', 'family_name', 'email', 'active')),
                         organization_id, user_id))
            action = 'user_restored'
        else:
            user_id, principal = str(uuid4()), _new_principal_id(cur, organization_id, fields['user_name'])
            cur.execute('INSERT INTO principals (organization_id,id,active) VALUES (%s,%s,%s)', (organization_id, principal, fields['active']))
            cur.execute('''INSERT INTO scim_users (organization_id,id,principal_id,user_name,external_id,display_name,given_name,family_name,email,active)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''', (organization_id, user_id, principal,
                *(fields[k] for k in ('user_name', 'external_id', 'display_name', 'given_name', 'family_name', 'email', 'active'))))
            action = 'user_created'
        sync_user(cur, organization_id, user_id, tenant_id=tenant_id)
        audit(cur, organization_id, actor=ACTOR, action=action, subject_type='scim_user', subject_id=user_id, user_name=fields['user_name'],
              active=fields['active'])
        return _user_row(cur, organization_id, user_id)


def get_user(connection, *, organization_id, user_id):
    with connection.cursor() as cur:
        return _user_row(cur, organization_id, user_id)


def list_users(connection, *, organization_id, attribute=None, value=None, start=1, count=100):
    where, params = '', []
    if attribute == 'username':
        where, params = ' AND lower(user_name)=lower(%s)', [value]
    elif attribute == 'externalid':
        where, params = ' AND external_id=%s', [value]
    elif attribute == 'id':
        where, params = ' AND id=%s', [value]
    elif attribute is not None:
        raise ScimError(400, 'Only userName, externalId and id can be filtered with eq', 'invalidFilter')
    with connection.cursor() as cur:
        total = cur.execute('SELECT count(*) FROM scim_users WHERE organization_id=%s AND deleted_at IS NULL' + where,
                            (organization_id, *params)).fetchone()[0]
        rows = cur.execute(f'SELECT {_USER_COLUMNS} FROM scim_users WHERE organization_id=%s AND deleted_at IS NULL{where} '
                           'ORDER BY created_at,id OFFSET %s LIMIT %s', (organization_id, *params, start - 1, count)).fetchall()
    return total, [dict(zip(_USER_COLUMNS.split(','), r)) for r in rows]


def _apply_user_path(fields: dict, path: str | None, value, op: str):
    if path is None:
        if not isinstance(value, dict):
            raise ScimError(400, 'A patch without a path needs an object value', 'invalidValue')
        for key, item in value.items():
            _apply_user_path(fields, key, item, op)
        return
    key = path.strip()
    lower = key.lower()
    if lower.startswith('urn:ietf:params:scim:schemas:core:2.0:user:'):
        lower = lower.split(':user:', 1)[1]
    removing = op == 'remove'
    if lower == 'active':
        fields['active'] = False if removing else _bool(value)
    elif lower == 'username':
        if removing:
            raise ScimError(400, 'userName cannot be removed', 'mutability')
        fields['user_name'] = _text(value, 256, 'userName', required=True)
    elif lower == 'externalid':
        fields['external_id'] = None if removing else _guid(value)
    elif lower == 'displayname':
        fields['display_name'] = None if removing else _text(value, 256, 'displayName')
    elif lower == 'name':
        name = value if isinstance(value, dict) else {}
        fields['given_name'] = None if removing else _text(name.get('givenName'), 128, 'name.givenName')
        fields['family_name'] = None if removing else _text(name.get('familyName'), 128, 'name.familyName')
    elif lower == 'name.givenname':
        fields['given_name'] = None if removing else _text(value, 128, 'name.givenName')
    elif lower == 'name.familyname':
        fields['family_name'] = None if removing else _text(value, 128, 'name.familyName')
    elif lower == 'emails' or lower.startswith('emails['):
        if removing:
            fields['email'] = None
        elif isinstance(value, list):
            fields['email'] = _user_fields({'userName': 'x', 'emails': value})['email']
        else:
            fields['email'] = _text(value, 320, 'emails.value')
    # Anything else (job title, department, manager...) is not kept.


def update_user(connection, *, organization_id, tenant_id, user_id, operations=None, replacement=None):
    """PATCH (operations) or PUT (replacement) a user."""
    with connection.transaction(), connection.cursor() as cur:
        current = _user_row(cur, organization_id, user_id, lock=True)
        if replacement is not None:
            fields = _user_fields(replacement)
        else:
            fields = {k: current[k] for k in ('user_name', 'external_id', 'display_name', 'given_name', 'family_name', 'email', 'active')}
            if not isinstance(operations, list) or not operations or len(operations) > 100:
                raise ScimError(400, 'Operations are required', 'invalidSyntax')
            for operation in operations:
                op = str(operation.get('op', '')).lower() if isinstance(operation, dict) else ''
                if op not in ('add', 'replace', 'remove'):
                    raise ScimError(400, 'op must be add, replace or remove', 'invalidSyntax')
                _apply_user_path(fields, operation.get('path'), operation.get('value'), op)
        _conflicts(cur, organization_id, fields, user_id)
        cur.execute('''UPDATE scim_users SET user_name=%s,external_id=%s,display_name=%s,given_name=%s,family_name=%s,email=%s,active=%s,
            version=version+1,updated_at=clock_timestamp() WHERE organization_id=%s AND id=%s''',
                    (*(fields[k] for k in ('user_name', 'external_id', 'display_name', 'given_name', 'family_name', 'email', 'active')),
                     organization_id, user_id))
        sync_user(cur, organization_id, user_id, tenant_id=tenant_id)
        changed = sorted(k for k in fields if fields[k] != current[k])
        if changed:
            audit(cur, organization_id, actor=ACTOR, action='user_updated', subject_type='scim_user', subject_id=user_id, changed=changed,
                  active=fields['active'])
        return _user_row(cur, organization_id, user_id)


def delete_user(connection, *, organization_id, tenant_id, user_id):
    """Retire, never delete: access stops, the principal and its history remain."""
    with connection.transaction(), connection.cursor() as cur:
        _user_row(cur, organization_id, user_id, lock=True)
        cur.execute('''UPDATE scim_users SET active=false,deleted_at=clock_timestamp(),version=version+1,updated_at=clock_timestamp()
            WHERE organization_id=%s AND id=%s''', (organization_id, user_id))
        cur.execute('DELETE FROM scim_group_members WHERE organization_id=%s AND user_id=%s', (organization_id, user_id))
        sync_user(cur, organization_id, user_id, tenant_id=tenant_id)
        audit(cur, organization_id, actor=ACTOR, action='user_deleted', subject_type='scim_user', subject_id=user_id)


# --- groups

def _group_row(cur, organization_id, group_id, *, members=True, lock=False):
    row = cur.execute('SELECT id,display_name,external_id,version,created_at,updated_at FROM scim_groups WHERE organization_id=%s AND id=%s AND deleted_at IS NULL'
                      + (' FOR UPDATE' if lock else ''), (organization_id, group_id)).fetchone()
    if row is None:
        raise ScimError(404, 'Group not found')
    group = dict(zip(('id', 'display_name', 'external_id', 'version', 'created_at', 'updated_at'), row))
    if members:
        group['members'] = [dict(zip(('value', 'display'), r)) for r in cur.execute('''SELECT u.id,coalesce(u.display_name,u.user_name)
            FROM scim_group_members m JOIN scim_users u ON (u.organization_id,u.id)=(m.organization_id,m.user_id)
            WHERE m.organization_id=%s AND m.group_id=%s ORDER BY u.id''', (organization_id, group_id)).fetchall()]
    return group


def _member_ids(cur, organization_id, values):
    ids = []
    for item in values if isinstance(values, list) else []:
        user_id = item.get('value') if isinstance(item, dict) else None
        if not isinstance(user_id, str) or not cur.execute('SELECT 1 FROM scim_users WHERE organization_id=%s AND id=%s AND deleted_at IS NULL',
                                                           (organization_id, user_id)).fetchone():
            raise ScimError(400, 'A member is not a provisioned user', 'invalidValue')
        ids.append(user_id)
    return ids


def _set_members(cur, organization_id, group_id, add=(), remove=(), replace=None):
    before = {r[0] for r in cur.execute('SELECT user_id FROM scim_group_members WHERE organization_id=%s AND group_id=%s', (organization_id, group_id)).fetchall()}
    after = set(replace) if replace is not None else (before | set(add)) - set(remove)
    for user_id in after - before:
        cur.execute('INSERT INTO scim_group_members VALUES (%s,%s,%s) ON CONFLICT DO NOTHING', (organization_id, group_id, user_id))
    for user_id in before - after:
        cur.execute('DELETE FROM scim_group_members WHERE organization_id=%s AND group_id=%s AND user_id=%s', (organization_id, group_id, user_id))
    return before ^ after


def create_group(connection, *, organization_id, tenant_id, body):
    name = _text(body.get('displayName'), 256, 'displayName', required=True)
    with connection.transaction(), connection.cursor() as cur:
        if cur.execute('SELECT 1 FROM scim_groups WHERE organization_id=%s AND lower(display_name)=lower(%s) AND deleted_at IS NULL',
                       (organization_id, name)).fetchone():
            raise ScimError(409, 'displayName is already in use', 'uniqueness')
        group_id = str(uuid4())
        cur.execute('INSERT INTO scim_groups (organization_id,id,display_name,external_id) VALUES (%s,%s,%s,%s)',
                    (organization_id, group_id, name, _text(body.get('externalId'), 256, 'externalId')))
        changed = _set_members(cur, organization_id, group_id, replace=_member_ids(cur, organization_id, body.get('members')))
        _sync_group_members(cur, organization_id, group_id, tenant_id, changed)
        audit(cur, organization_id, actor=ACTOR, action='group_created', subject_type='scim_group', subject_id=group_id, display_name=name)
        return _group_row(cur, organization_id, group_id)


def get_group(connection, *, organization_id, group_id, members=True):
    with connection.cursor() as cur:
        return _group_row(cur, organization_id, group_id, members=members)


def list_groups(connection, *, organization_id, attribute=None, value=None, start=1, count=100, members=True):
    where, params = '', []
    if attribute == 'displayname':
        where, params = ' AND lower(display_name)=lower(%s)', [value]
    elif attribute == 'externalid':
        where, params = ' AND external_id=%s', [value]
    elif attribute == 'id':
        where, params = ' AND id=%s', [value]
    elif attribute is not None:
        raise ScimError(400, 'Only displayName, externalId and id can be filtered with eq', 'invalidFilter')
    with connection.cursor() as cur:
        total = cur.execute('SELECT count(*) FROM scim_groups WHERE organization_id=%s AND deleted_at IS NULL' + where, (organization_id, *params)).fetchone()[0]
        ids = [r[0] for r in cur.execute(f'SELECT id FROM scim_groups WHERE organization_id=%s AND deleted_at IS NULL{where} ORDER BY created_at,id OFFSET %s LIMIT %s',
                                         (organization_id, *params, start - 1, count)).fetchall()]
        return total, [_group_row(cur, organization_id, g, members=members) for g in ids]


_MEMBER_FILTER = re.compile(r'^members\[value eq "([^"]{1,100})"\]$', re.IGNORECASE)


def update_group(connection, *, organization_id, tenant_id, group_id, operations=None, replacement=None):
    with connection.transaction(), connection.cursor() as cur:
        current = _group_row(cur, organization_id, group_id, lock=True)
        name, external = current['display_name'], current['external_id']
        add, remove, replace = [], [], None
        if replacement is not None:
            name = _text(replacement.get('displayName'), 256, 'displayName', required=True)
            external = _text(replacement.get('externalId'), 256, 'externalId')
            replace = _member_ids(cur, organization_id, replacement.get('members'))
        else:
            if not isinstance(operations, list) or not operations or len(operations) > 100:
                raise ScimError(400, 'Operations are required', 'invalidSyntax')
            for operation in operations:
                op = str(operation.get('op', '')).lower() if isinstance(operation, dict) else ''
                path, value = operation.get('path') if isinstance(operation, dict) else None, operation.get('value') if isinstance(operation, dict) else None
                lower = path.lower().strip() if isinstance(path, str) else None
                if op not in ('add', 'replace', 'remove'):
                    raise ScimError(400, 'op must be add, replace or remove', 'invalidSyntax')
                if lower is None and isinstance(value, dict):
                    if 'displayName' in value:
                        name = _text(value['displayName'], 256, 'displayName', required=True)
                    if 'externalId' in value:
                        external = _text(value['externalId'], 256, 'externalId')
                    if 'members' in value:
                        ids = _member_ids(cur, organization_id, value['members'])
                        add, replace = (add + ids, replace) if op == 'add' else (add, ids)
                elif lower == 'displayname':
                    name = _text(value, 256, 'displayName', required=True)
                elif lower == 'externalid':
                    external = None if op == 'remove' else _text(value, 256, 'externalId')
                elif lower == 'members':
                    if op == 'add':
                        add += _member_ids(cur, organization_id, value)
                    elif op == 'replace':
                        replace = _member_ids(cur, organization_id, value)
                    elif value is None:
                        replace = []
                    else:
                        remove += [m.get('value') for m in value if isinstance(m, dict)]
                elif lower and _MEMBER_FILTER.match(path.strip()) and op == 'remove':
                    remove.append(_MEMBER_FILTER.match(path.strip()).group(1))
                else:
                    raise ScimError(400, 'Unsupported group attribute', 'invalidPath')
        if name.lower() != current['display_name'].lower() and cur.execute(
                'SELECT 1 FROM scim_groups WHERE organization_id=%s AND lower(display_name)=lower(%s) AND deleted_at IS NULL AND id<>%s',
                (organization_id, name, group_id)).fetchone():
            raise ScimError(409, 'displayName is already in use', 'uniqueness')
        cur.execute('''UPDATE scim_groups SET display_name=%s,external_id=%s,version=version+1,updated_at=clock_timestamp()
            WHERE organization_id=%s AND id=%s''', (name, external, organization_id, group_id))
        if replace is not None:
            changed = _set_members(cur, organization_id, group_id, replace=set(replace) | set(add))
        else:
            changed = _set_members(cur, organization_id, group_id, add=add, remove=remove)
        _sync_group_members(cur, organization_id, group_id, tenant_id, changed)
        if changed or name != current['display_name']:
            audit(cur, organization_id, actor=ACTOR, action='group_updated', subject_type='scim_group', subject_id=group_id,
                  members_changed=len(changed), renamed=name != current['display_name'])
        return _group_row(cur, organization_id, group_id)


def delete_group(connection, *, organization_id, tenant_id, group_id):
    with connection.transaction(), connection.cursor() as cur:
        _group_row(cur, organization_id, group_id, members=False, lock=True)
        changed = _set_members(cur, organization_id, group_id, replace=[])
        cur.execute('UPDATE scim_groups SET deleted_at=clock_timestamp(),version=version+1 WHERE organization_id=%s AND id=%s', (organization_id, group_id))
        _sync_group_members(cur, organization_id, group_id, tenant_id, changed)
        audit(cur, organization_id, actor=ACTOR, action='group_deleted', subject_type='scim_group', subject_id=group_id)


# --- role mappings (administrator)

def map_group(connection, *, organization_id, tenant_id, workspace_id, group_name, role, actor, active=True):
    """Members of the Entra group get this role in the workspace (the highest mapped role wins)."""
    if role not in ROLE_RANK:
        raise ScimError(400, 'role must be employee, reviewer or owner')
    with connection.transaction(), connection.cursor() as cur:
        row = cur.execute('SELECT id FROM scim_groups WHERE organization_id=%s AND lower(display_name)=lower(%s) AND deleted_at IS NULL',
                          (organization_id, group_name)).fetchone()
        if row is None:
            raise ScimError(404, 'No provisioned group with that name; assign the group to the Ruleledger app in Entra first')
        if not cur.execute('SELECT 1 FROM workspaces WHERE organization_id=%s AND id=%s', (organization_id, workspace_id)).fetchone():
            raise ScimError(404, 'No such workspace')
        cur.execute('''INSERT INTO group_role_mappings (organization_id,workspace_id,group_id,role,active,set_by) VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT (organization_id,workspace_id,group_id) DO UPDATE SET role=EXCLUDED.role,active=EXCLUDED.active,set_by=EXCLUDED.set_by,
            set_at=clock_timestamp()''', (organization_id, workspace_id, row[0], role, active, actor))
        audit(cur, organization_id, actor=actor, action='group_role_mapped' if active else 'group_role_unmapped', subject_type='scim_group',
              subject_id=row[0], workspace_id=workspace_id, role=role)
        _sync_group_members(cur, organization_id, row[0], tenant_id, actor=actor)
