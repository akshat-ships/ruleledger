"""Administrator commands run by the deployment operator, not through the web app.

    python -m ruleledger.admin link-teams --workspace ap --by admin-id --principal priya \\
        --tenant <entra-tenant-id> --object-id <entra-object-id>
    python -m ruleledger.admin unlink-teams --workspace ap --by admin-id --tenant <id> --object-id <id>
    python -m ruleledger.admin map-group --workspace ap --by admin-id --group "AP Owners" --role owner
    python -m ruleledger.admin unmap-group --workspace ap --by admin-id --group "AP Owners"

Linking a Teams account lets that account act as the person in the Teams bot, so it is an
administrator step (not a workspace owner's) and is audited. Uses the database owner connection in
RULELEDGER_ADMIN_DATABASE_URL. Links are deactivated, never deleted. With SCIM provisioning, Teams accounts
are linked automatically from each user's Entra object ID; manual linking is for tenants without SCIM.

Group mappings decide workspace roles for provisioned people: members of a mapped Entra group get that
role (the highest mapped role wins); people in no mapped group lose access to that workspace.
"""

from __future__ import annotations

import argparse
import os
import sys
from uuid import UUID

from ruleledger.persistence.audit import record

TEAMS_ISSUER = 'urn:ruleledger:teams:{}'


class AdminRejected(ValueError):
    pass


def _guid(value: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise AdminRejected('Tenant and object IDs must be GUIDs') from None


def _actor(cur, organization_id, workspace_id, actor):
    if not cur.execute('''SELECT 1 FROM workspace_memberships m JOIN principals p ON (p.organization_id,p.id)=(m.organization_id,m.principal_id)
            WHERE m.organization_id=%s AND m.workspace_id=%s AND m.principal_id=%s AND m.role='owner' AND m.active AND p.active''',
                       (organization_id, workspace_id, actor)).fetchone():
        raise AdminRejected('The acting administrator must be an active owner of the workspace')


def link_teams(connection, *, organization_id, workspace_id, actor, principal_id, tenant_id, object_id, replace=False):
    issuer, subject = TEAMS_ISSUER.format(_guid(tenant_id)), _guid(object_id)
    with connection.transaction(), connection.cursor() as cur:
        _actor(cur, organization_id, workspace_id, actor)
        if not cur.execute('''SELECT 1 FROM principals p JOIN workspace_memberships m ON (m.organization_id,m.principal_id)=(p.organization_id,p.id)
                WHERE p.organization_id=%s AND p.id=%s AND p.active AND m.workspace_id=%s AND m.active''',
                           (organization_id, principal_id, workspace_id)).fetchone():
            raise AdminRejected('That person is not an active member of the workspace')
        existing = cur.execute('SELECT principal_id,active FROM identity_bindings WHERE organization_id=%s AND issuer=%s AND subject=%s FOR UPDATE',
                               (organization_id, issuer, subject)).fetchone()
        if existing and existing[0] != principal_id and not replace:
            raise AdminRejected('That Teams account is linked to someone else; pass --replace to move it')
        cur.execute('''INSERT INTO identity_bindings (organization_id,issuer,subject,principal_id,active) VALUES (%s,%s,%s,%s,true)
            ON CONFLICT (organization_id,issuer,subject) DO UPDATE SET principal_id=EXCLUDED.principal_id,active=true''',
                    (organization_id, issuer, subject, principal_id))
        record(cur, (organization_id, workspace_id), actor=actor, action='teams_account_linked', subject_type='principal', subject_id=principal_id,
               tenant_id=_guid(tenant_id), object_id=subject, replaced=existing[0] if existing and existing[0] != principal_id else None)


def unlink_teams(connection, *, organization_id, workspace_id, actor, tenant_id, object_id):
    issuer, subject = TEAMS_ISSUER.format(_guid(tenant_id)), _guid(object_id)
    with connection.transaction(), connection.cursor() as cur:
        _actor(cur, organization_id, workspace_id, actor)
        row = cur.execute('''UPDATE identity_bindings SET active=false WHERE organization_id=%s AND issuer=%s AND subject=%s AND active
            RETURNING principal_id''', (organization_id, issuer, subject)).fetchone()
        if row is None:
            raise AdminRejected('No active link for that Teams account')
        record(cur, (organization_id, workspace_id), actor=actor, action='teams_account_unlinked', subject_type='principal', subject_id=row[0],
               tenant_id=_guid(tenant_id), object_id=subject)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m ruleledger.admin', description='Ruleledger administrator commands')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('map-group', 'unmap-group'):
        cmd = commands.add_parser(name)
        cmd.add_argument('--workspace', required=True)
        cmd.add_argument('--by', required=True, help='principal ID of the administrator doing this')
        cmd.add_argument('--group', required=True, help='Entra group display name, as provisioned')
        if name == 'map-group':
            cmd.add_argument('--role', required=True, choices=('employee', 'reviewer', 'owner'))
    for name in ('link-teams', 'unlink-teams'):
        cmd = commands.add_parser(name)
        cmd.add_argument('--workspace', required=True)
        cmd.add_argument('--by', required=True, help='principal ID of the administrator doing this (a workspace owner)')
        cmd.add_argument('--tenant', required=True, help='Entra tenant ID')
        cmd.add_argument('--object-id', required=True, help="the person's Entra object ID")
        if name == 'link-teams':
            cmd.add_argument('--principal', required=True, help='Ruleledger principal ID to link')
            cmd.add_argument('--replace', action='store_true', help='move a Teams account already linked to someone else')
    args = parser.parse_args(argv)
    url, org = os.environ.get('RULELEDGER_ADMIN_DATABASE_URL'), os.environ.get('RULELEDGER_ORGANIZATION_ID')
    if not url or not org:
        parser.exit(2, 'Set RULELEDGER_ADMIN_DATABASE_URL and RULELEDGER_ORGANIZATION_ID\n')
    import psycopg
    try:
        with psycopg.connect(url, autocommit=True, connect_timeout=5) as conn:
            if args.command in ('map-group', 'unmap-group'):
                from ruleledger.persistence.provisioning import ScimError, map_group
                tenant = os.environ.get('RULELEDGER_ENTRA_TENANT_ID') or None
                try:
                    with conn.cursor() as cur:
                        _actor(cur, org, args.workspace, args.by)
                    map_group(conn, organization_id=org, tenant_id=tenant, workspace_id=args.workspace, group_name=args.group,
                              role=getattr(args, 'role', 'employee'), actor=args.by, active=args.command == 'map-group')
                except ScimError as exc:
                    raise AdminRejected(exc.detail) from None
                print('Mapped.' if args.command == 'map-group' else 'Unmapped.')
                return 0
            common = dict(organization_id=org, workspace_id=args.workspace, actor=args.by, tenant_id=args.tenant, object_id=args.object_id)
            if args.command == 'link-teams':
                link_teams(conn, principal_id=args.principal, replace=args.replace, **common)
                print(f'Linked the Teams account to {args.principal}.')
            else:
                unlink_teams(conn, **common)
                print('Unlinked the Teams account.')
    except AdminRejected as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
