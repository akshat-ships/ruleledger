"""Administrator commands run by the deployment operator, not through the web app.

    python -m ruleledger.admin link-teams --workspace ap --by admin-id --principal priya \\
        --tenant <entra-tenant-id> --object-id <entra-object-id>
    python -m ruleledger.admin unlink-teams --workspace ap --by admin-id --tenant <id> --object-id <id>
    python -m ruleledger.admin map-group --workspace ap --by admin-id --group "AP Owners" --role owner
    python -m ruleledger.admin unmap-group --workspace ap --by admin-id --group "AP Owners"
    python -m ruleledger.admin purge-source --source <id> --by owner-a --approved-by owner-b --reason "..." [--revision r1]
    python -m ruleledger.admin delete-objects          # after a purge, with S3 delete rights (see DATA_RETENTION.md)
    python -m ruleledger.admin erase-person --principal <id> --by owner-a --approved-by owner-b --reason "..."
    python -m ruleledger.admin set-retention --by owner-a --answer-days 365 --notification-days 365 --rejected-upload-days 30
    python -m ruleledger.admin apply-retention         # daily, from the deployment scheduler
    python -m ruleledger.admin ops-status              # queue depths, failures, backlog, spend
    python -m ruleledger.admin suspend-person --principal <id> --by admin-id --reason "..." [--reference INC-1]
    python -m ruleledger.admin lift-suspension --principal <id> --by admin-id --reason "..."
    python -m ruleledger.admin link-google --workspace ap --principal <id> --account <Google account ID> --by <admin>
    python -m ruleledger.admin activate-google-connection --workspace ap --request <id> --readers-group ap-team@example.com --by <admin> --statement "..."
    python -m ruleledger.admin grant-admin --principal <id> --by operator-id   # Administration page in the app
    python -m ruleledger.admin revoke-admin --principal <id> --by operator-id
    python -m ruleledger.admin export-audit --since 2026-01-01 --until 2027-01-01 --out audit.jsonl
    python -m ruleledger.admin verify-audit audit.jsonl
    python -m ruleledger.admin export-corrections --workspace ap --by owner-id --since 2026-11-01 --until 2027-01-01 --out ~/private/corrections.json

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
from ruleledger.persistence.provisioning import TEAMS_ISSUER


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


def grant_admin(connection, *, organization_id, principal_id, actor, active=True):
    """Organization administrators are made only here, by the operator: the app cannot create one."""
    from ruleledger.persistence.provisioning import audit
    with connection.transaction(), connection.cursor() as cur:
        if active and not cur.execute('SELECT 1 FROM principals WHERE organization_id=%s AND id=%s AND active', (organization_id, principal_id)).fetchone():
            raise AdminRejected('No active person with that ID')
        if active:
            cur.execute('''INSERT INTO organization_admins (organization_id,principal_id,granted_by,active) VALUES (%s,%s,%s,true)
                ON CONFLICT (organization_id,principal_id) DO UPDATE SET active=true,granted_by=EXCLUDED.granted_by,granted_at=clock_timestamp()''',
                        (organization_id, principal_id, actor))
        elif cur.execute('UPDATE organization_admins SET active=false WHERE organization_id=%s AND principal_id=%s AND active RETURNING 1',
                         (organization_id, principal_id)).fetchone() is None:
            raise AdminRejected('That person is not an administrator')
        audit(cur, organization_id, actor=actor, action='admin_granted' if active else 'admin_revoked', subject_type='principal',
              subject_id=principal_id)


def link_teams(connection, *, organization_id, workspace_id, actor, principal_id, tenant_id, object_id, replace=False, admin_verified=False):
    issuer, subject = TEAMS_ISSUER.format(_guid(tenant_id)), _guid(object_id)
    with connection.transaction(), connection.cursor() as cur:
        if not admin_verified:  # the app checks organization administrators itself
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


def unlink_teams(connection, *, organization_id, workspace_id, actor, tenant_id, object_id, admin_verified=False):
    issuer, subject = TEAMS_ISSUER.format(_guid(tenant_id)), _guid(object_id)
    with connection.transaction(), connection.cursor() as cur:
        if not admin_verified:  # the app checks organization administrators itself
            _actor(cur, organization_id, workspace_id, actor)
        row = cur.execute('''UPDATE identity_bindings SET active=false WHERE organization_id=%s AND issuer=%s AND subject=%s AND active
            RETURNING principal_id''', (organization_id, issuer, subject)).fetchone()
        if row is None:
            raise AdminRejected('No active link for that Teams account')
        record(cur, (organization_id, workspace_id), actor=actor, action='teams_account_unlinked', subject_type='principal', subject_id=row[0],
               tenant_id=_guid(tenant_id), object_id=subject)


def link_slack(connection, *, organization_id, workspace_id, actor, principal_id, team, user, replace=False, active=True, admin_verified=False):
    """Map a Slack account to a person (or, with active=False, unmap it). Unmapped Slack users never get access."""
    from ruleledger.ingestion.connector_contract import ConnectorRejected
    from ruleledger.ingestion.slack import slack_issuer, user_id
    try:
        issuer, subject = slack_issuer(team), user_id(user)
    except ConnectorRejected:
        raise AdminRejected('Slack workspace IDs start with T, user IDs with U or W') from None
    with connection.transaction(), connection.cursor() as cur:
        if not admin_verified:  # the app checks organization administrators itself
            _actor(cur, organization_id, workspace_id, actor)
        if not active:
            row = cur.execute('''UPDATE identity_bindings SET active=false WHERE organization_id=%s AND issuer=%s AND subject=%s AND active
                RETURNING principal_id''', (organization_id, issuer, subject)).fetchone()
            if row is None:
                raise AdminRejected('No active link for that Slack account')
            record(cur, (organization_id, workspace_id), actor=actor, action='slack_account_unlinked', subject_type='principal', subject_id=row[0],
                   team=team, user=subject)
            return
        if not cur.execute('''SELECT 1 FROM principals p JOIN workspace_memberships m ON (m.organization_id,m.principal_id)=(p.organization_id,p.id)
                WHERE p.organization_id=%s AND p.id=%s AND p.active AND m.workspace_id=%s AND m.active''',
                           (organization_id, principal_id, workspace_id)).fetchone():
            raise AdminRejected('That person is not an active member of the workspace')
        existing = cur.execute('SELECT principal_id FROM identity_bindings WHERE organization_id=%s AND issuer=%s AND subject=%s FOR UPDATE',
                               (organization_id, issuer, subject)).fetchone()
        if existing and existing[0] != principal_id and not replace:
            raise AdminRejected('That Slack account is linked to someone else; pass --replace to move it')
        cur.execute('''INSERT INTO identity_bindings (organization_id,issuer,subject,principal_id,active) VALUES (%s,%s,%s,%s,true)
            ON CONFLICT (organization_id,issuer,subject) DO UPDATE SET principal_id=EXCLUDED.principal_id,active=true''',
                    (organization_id, issuer, subject, principal_id))
        record(cur, (organization_id, workspace_id), actor=actor, action='slack_account_linked', subject_type='principal', subject_id=principal_id,
               team=team, user=subject, replaced=existing[0] if existing and existing[0] != principal_id else None)


def link_google(connection, *, organization_id, workspace_id, actor, principal_id, account, replace=False, active=True, admin_verified=False):
    """Map a Google account (by its account ID, the `sub` of Google sign-in) to a person, or unmap it."""
    from ruleledger.ingestion.connector_contract import ConnectorRejected
    from ruleledger.ingestion.google_workspace import GOOGLE_ISSUER, account_id
    try:
        subject = account_id(account)
    except ConnectorRejected:
        raise AdminRejected('A Google account ID is 5 to 30 digits (Admin console: the user\'s ID)') from None
    with connection.transaction(), connection.cursor() as cur:
        if not admin_verified:
            _actor(cur, organization_id, workspace_id, actor)
        if not active:
            row = cur.execute('''UPDATE identity_bindings SET active=false WHERE organization_id=%s AND issuer=%s AND subject=%s AND active
                RETURNING principal_id''', (organization_id, GOOGLE_ISSUER, subject)).fetchone()
            if row is None:
                raise AdminRejected('No active link for that Google account')
            record(cur, (organization_id, workspace_id), actor=actor, action='google_account_unlinked', subject_type='principal', subject_id=row[0],
                   account=subject)
            return
        if not cur.execute('''SELECT 1 FROM principals p JOIN workspace_memberships m ON (m.organization_id,m.principal_id)=(p.organization_id,p.id)
                WHERE p.organization_id=%s AND p.id=%s AND p.active AND m.workspace_id=%s AND m.active''',
                           (organization_id, principal_id, workspace_id)).fetchone():
            raise AdminRejected('That person is not an active member of the workspace')
        existing = cur.execute('SELECT principal_id FROM identity_bindings WHERE organization_id=%s AND issuer=%s AND subject=%s FOR UPDATE',
                               (organization_id, GOOGLE_ISSUER, subject)).fetchone()
        if existing and existing[0] != principal_id and not replace:
            raise AdminRejected('That Google account is linked to someone else; pass --replace to move it')
        cur.execute('''INSERT INTO identity_bindings (organization_id,issuer,subject,principal_id,active) VALUES (%s,%s,%s,%s,true)
            ON CONFLICT (organization_id,issuer,subject) DO UPDATE SET principal_id=EXCLUDED.principal_id,active=true''',
                    (organization_id, GOOGLE_ISSUER, subject, principal_id))
        record(cur, (organization_id, workspace_id), actor=actor, action='google_account_linked', subject_type='principal', subject_id=principal_id,
               account=subject, replaced=existing[0] if existing and existing[0] != principal_id else None)


def google_key_info():
    """The service account key, from the file named by RULELEDGER_GOOGLE_SERVICE_ACCOUNT_FILE (never from the command line)."""
    path = os.environ.get('RULELEDGER_GOOGLE_SERVICE_ACCOUNT_FILE')
    if not path:
        raise AdminRejected('Set RULELEDGER_GOOGLE_SERVICE_ACCOUNT_FILE')
    import json
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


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
    for name in ('link-slack', 'unlink-slack'):
        cmd = commands.add_parser(name)
        cmd.add_argument('--workspace', required=True)
        cmd.add_argument('--by', required=True, help='principal ID of the administrator doing this (a workspace owner)')
        cmd.add_argument('--team', required=True, help='Slack workspace ID (T...)')
        cmd.add_argument('--user', required=True, help="the person's Slack user ID (U...)")
        if name == 'link-slack':
            cmd.add_argument('--principal', required=True, help='Ruleledger principal ID to link')
            cmd.add_argument('--replace', action='store_true')
    cmd = commands.add_parser('activate-slack', help='activate an approved Slack channel request (needs RULELEDGER_SLACK_BOT_TOKEN)')
    cmd.add_argument('--workspace', required=True)
    cmd.add_argument('--request', required=True, help='onboarding request ID, approved by an administrator')
    cmd = commands.add_parser('activate-teams-channel', help='activate an approved Teams channel request by channel membership '
                              '(needs RULELEDGER_TEAMS_TENANT_ID, RULELEDGER_TEAMS_BOT_APP_ID, RULELEDGER_TEAMS_APP_SECRET)')
    cmd.add_argument('--workspace', required=True)
    cmd.add_argument('--request', required=True, help='onboarding request ID, approved by an administrator')
    cmd = commands.add_parser('activate-group-connection', help='activate an approved shared mailbox or SharePoint library request for a '
                              'whole team: the members of one Entra group read it (needs RULELEDGER_MICROSOFT_TENANT_ID, '
                              'RULELEDGER_MICROSOFT_APP_ID, RULELEDGER_MICROSOFT_APP_SECRET)')
    cmd.add_argument('--workspace', required=True)
    cmd.add_argument('--request', required=True, help='onboarding request ID, approved by an administrator')
    cmd.add_argument('--readers-group', required=True, help='Entra group object ID whose members read the mailbox or library')
    cmd.add_argument('--by', required=True)
    cmd.add_argument('--statement', required=True, help='why this group may read it, e.g. "AP Team has Full Access to ap-changes@"')
    cmd.add_argument('--download-host', action='append', default=[], help='SharePoint download host for libraries, e.g. contoso.sharepoint.com')
    for name in ('link-google', 'unlink-google'):
        cmd = commands.add_parser(name, help='map a Google account ID to a person (or remove the link)')
        cmd.add_argument('--workspace', required=True)
        cmd.add_argument('--account', required=True, help='Google account ID (digits)')
        cmd.add_argument('--by', required=True)
        if name == 'link-google':
            cmd.add_argument('--principal', required=True)
            cmd.add_argument('--replace', action='store_true')
    cmd = commands.add_parser('activate-google-connection', help='activate an approved Google shared drive or Gmail label request; the '
                              'members of one Google group read it (needs RULELEDGER_GOOGLE_SERVICE_ACCOUNT_FILE, RULELEDGER_GOOGLE_DOMAIN, '
                              'RULELEDGER_GOOGLE_ADMIN_SUBJECT)')
    cmd.add_argument('--workspace', required=True)
    cmd.add_argument('--request', required=True)
    cmd.add_argument('--readers-group', required=True, help='Google group email whose members read it')
    cmd.add_argument('--by', required=True)
    cmd.add_argument('--statement', required=True)
    purge = commands.add_parser('purge-source', help='remove a source and everything derived from it (cannot be undone)')
    purge.add_argument('--source', required=True)
    purge.add_argument('--revision', action='append', help='only these revisions (repeatable); default all')
    erase = commands.add_parser('erase-person', help="erase a person's questions, submissions, contacts and profile (cannot be undone)")
    erase.add_argument('--principal', required=True)
    for cmd in (purge, erase):
        cmd.add_argument('--by', required=True, help='owner requesting it')
        cmd.add_argument('--approved-by', required=True, help='a different owner approving it')
        cmd.add_argument('--reason', required=True)
        cmd.add_argument('--reference', help='ticket or request reference')
        cmd.add_argument('--yes', action='store_true', help='confirm; without it nothing is changed')
    commands.add_parser('delete-objects', help='delete object-store versions left by purges (needs AWS credentials with s3:DeleteObjectVersion)')
    retention = commands.add_parser('set-retention')
    retention.add_argument('--by', required=True)
    for name, low, high in (('answer-days', 30, 3650), ('notification-days', 30, 3650), ('rejected-upload-days', 7, 3650)):
        retention.add_argument('--' + name, type=int, required=True, help=f'{low}-{high}')
    commands.add_parser('apply-retention')
    commands.add_parser('ops-status', help='Queue depths, failures, index backlog and model spend (counts only)')
    cmd = commands.add_parser('suspend-person', help='cut one person off everywhere at once; Entra sync cannot undo it')
    cmd.add_argument('--principal', required=True)
    cmd.add_argument('--by', required=True)
    cmd.add_argument('--reason', required=True)
    cmd.add_argument('--reference')
    cmd = commands.add_parser('lift-suspension', help='restore what was active before the suspension')
    cmd.add_argument('--principal', required=True)
    cmd.add_argument('--by', required=True)
    cmd.add_argument('--reason', required=True)
    for name, text in (('grant-admin', 'let a person administer the organization in the app'), ('revoke-admin', 'remove an administrator')):
        cmd = commands.add_parser(name, help=text)
        cmd.add_argument('--principal', required=True)
        cmd.add_argument('--by', required=True)
    export = commands.add_parser('export-audit')
    export.add_argument('--since', required=True, help='YYYY-MM-DD (UTC)')
    export.add_argument('--until', required=True, help='YYYY-MM-DD (UTC), exclusive')
    export.add_argument('--out', required=True)
    corrections = commands.add_parser('export-corrections', help="owners' corrections of extraction as a labelled evaluation set "
                                      '(contains customer text; written only outside the repository)')
    corrections.add_argument('--workspace', required=True)
    corrections.add_argument('--by', required=True, help='an active owner of the workspace; recorded in the audit log')
    corrections.add_argument('--since', required=True, help='YYYY-MM-DD (UTC)')
    corrections.add_argument('--until', required=True, help='YYYY-MM-DD (UTC), exclusive')
    corrections.add_argument('--out', required=True)
    cmd = commands.add_parser('provision-roles', help='create or reset the production database roles to their exact grants '
                              '(run as the migration role; ADR-110)')
    cmd.add_argument('--passwords-file', required=True, help='owner-only JSON of login role to password')
    cmd = commands.add_parser('verify-roles', help='log in as each production role and prove its start-up check and tenant fence')
    cmd.add_argument('--passwords-file', required=True)
    cmd.add_argument('--evidence', required=True, help='where to write the evidence JSON (no secrets)')
    verify = commands.add_parser('verify-audit')
    verify.add_argument('file')
    args = parser.parse_args(argv)
    if args.command == 'verify-audit':
        from pathlib import Path
        from ruleledger.persistence.audit_export import verify
        try:
            print(f'{verify(Path(args.file))} records, chain intact.')
        except (ValueError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        return 0
    url, org = os.environ.get('RULELEDGER_ADMIN_DATABASE_URL'), os.environ.get('RULELEDGER_ORGANIZATION_ID')
    if not url or not org:
        parser.exit(2, 'Set RULELEDGER_ADMIN_DATABASE_URL and RULELEDGER_ORGANIZATION_ID\n')
    import psycopg
    try:
        with psycopg.connect(url, autocommit=True, connect_timeout=5) as conn:
            if args.command in ('suspend-person', 'lift-suspension'):
                from ruleledger.persistence import suspension
                try:
                    if args.command == 'suspend-person':
                        result = suspension.suspend_person(conn, organization_id=org, principal_id=args.principal, actor=args.by,
                                                           reason=args.reason, reference=args.reference)
                        print(f"Suspended: {result['bindings']} identity links and {result['memberships']} memberships turned off.")
                    else:
                        result = suspension.lift_suspension(conn, organization_id=org, principal_id=args.principal, actor=args.by, reason=args.reason)
                        print('Lifted; previous access restored.' if result['restored'] else
                              'Lifted, but Entra has deactivated this person, so they stay inactive.')
                except suspension.SuspensionRejected as exc:
                    print(str(exc), file=sys.stderr)
                    return 1
                return 0
            if args.command in ('grant-admin', 'revoke-admin'):
                try:
                    grant_admin(conn, organization_id=org, principal_id=args.principal, actor=args.by, active=args.command == 'grant-admin')
                except AdminRejected as exc:
                    print(str(exc), file=sys.stderr)
                    return 1
                print('Granted.' if args.command == 'grant-admin' else 'Revoked.')
                return 0
            if args.command in ('provision-roles', 'verify-roles'):
                import json
                from pathlib import Path
                from ruleledger import role_provisioning as rp
                try:
                    passwords = rp.load_passwords(Path(args.passwords_file).expanduser())
                    if args.command == 'provision-roles':
                        print(json.dumps(rp.provision(conn, passwords), indent=2))
                    else:
                        evidence = rp.verify_all(url, passwords, organization_id=org)
                        rp.write_evidence(evidence, Path(args.evidence).expanduser())
                        print(f"Verified {len(evidence['roles'])} roles; evidence written to {args.evidence}")
                except (rp.ProvisioningRejected, RuntimeError) as exc:
                    print(str(exc), file=sys.stderr)
                    return 1
                return 0
            if args.command == 'export-corrections':
                import json
                from datetime import UTC, datetime
                from pathlib import Path
                from ruleledger.persistence import corrections
                try:
                    since, until = (datetime.fromisoformat(v).replace(tzinfo=UTC) for v in (args.since, args.until))
                    suite = corrections.export_corrections(conn, organization_id=org, workspace_id=args.workspace, actor=args.by,
                                                           since=since, until=until)
                    print(json.dumps(corrections.write(suite, Path(args.out).expanduser()), indent=2))
                except corrections.CorrectionsRejected as exc:
                    print(str(exc), file=sys.stderr)
                    return 1
                return 0
            if args.command == 'ops-status':
                import json
                from ruleledger.persistence.ops_metrics import snapshot
                print(json.dumps(snapshot(conn, org), indent=2))
                return 0
            if args.command in ('purge-source', 'erase-person', 'delete-objects', 'set-retention', 'apply-retention', 'export-audit'):
                return _data_command(conn, org, args)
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
            if args.command in ('link-slack', 'unlink-slack'):
                link_slack(conn, organization_id=org, workspace_id=args.workspace, actor=args.by, principal_id=getattr(args, 'principal', None),
                           team=args.team, user=args.user, replace=getattr(args, 'replace', False), active=args.command == 'link-slack')
                print('Linked the Slack account.' if args.command == 'link-slack' else 'Unlinked the Slack account.')
                return 0
            if args.command == 'activate-slack':
                from ruleledger.ingestion.slack import SlackClient
                from ruleledger.persistence.slack_activation import activate_slack
                token = os.environ.get('RULELEDGER_SLACK_BOT_TOKEN')
                try:
                    client = SlackClient(token_provider=lambda: token, enabled=bool(token))
                    result = activate_slack(conn, organization_id=org, workspace_id=args.workspace, request_id=args.request, client=client)
                except Exception as exc:
                    raise AdminRejected(f'Slack activation failed: {exc}'[:300]) from None
                print(f"Activated: connection {result['connection_id']}, {result['members']} channel members.")
                return 0
            if args.command in ('link-google', 'unlink-google'):
                try:
                    link_google(conn, organization_id=org, workspace_id=args.workspace, actor=args.by, principal_id=getattr(args, 'principal', None),
                                account=args.account, replace=getattr(args, 'replace', False), active=args.command == 'link-google')
                except AdminRejected as exc:
                    print(str(exc), file=sys.stderr)
                    return 1
                print('Linked.' if args.command == 'link-google' else 'Unlinked.')
                return 0
            if args.command == 'activate-google-connection':
                from ruleledger.persistence.google_activation import activate_google_connection
                try:
                    result = activate_google_connection(conn, organization_id=org, workspace_id=args.workspace, request_id=args.request,
                                                        domain=os.environ.get('RULELEDGER_GOOGLE_DOMAIN'), group=args.readers_group,
                                                        key_info=google_key_info(), admin_subject=os.environ.get('RULELEDGER_GOOGLE_ADMIN_SUBJECT'),
                                                        actor=args.by, statement=args.statement)
                except Exception as exc:
                    print(f'Activation failed: {exc}'[:300], file=sys.stderr)
                    return 1
                print(f"Activated: connection {result['connection_id']}; the {result['members']} members of {result['group_name']} "
                      'can see what it brings in.')
                return 0
            if args.command == 'activate-group-connection':
                from ruleledger.ingestion.microsoft_transport import EntraApplicationToken
                from ruleledger.persistence.group_activation import activate_group_connection
                tenant, app = os.environ.get('RULELEDGER_MICROSOFT_TENANT_ID'), os.environ.get('RULELEDGER_MICROSOFT_APP_ID')
                secret = os.environ.get('RULELEDGER_MICROSOFT_APP_SECRET')
                try:
                    token = EntraApplicationToken(tenant_id=tenant, client_id=app, secret_provider=lambda: secret, enabled=bool(secret))
                    result = activate_group_connection(conn, organization_id=org, workspace_id=args.workspace, request_id=args.request,
                                                       tenant_id=tenant, group_id=args.readers_group, token_source=token, actor=args.by,
                                                       statement=args.statement, download_hosts=frozenset(h.lower() for h in args.download_host))
                except Exception as exc:
                    raise AdminRejected(f'Activation failed: {exc}'[:300]) from None
                print(f"Activated: connection {result['connection_id']}; the {result['members']} members of {result['group_name']} "
                      'can see what it brings in.')
                return 0
            if args.command == 'activate-teams-channel':
                from ruleledger.ingestion.microsoft_transport import EntraApplicationToken
                from ruleledger.persistence.teams_activation import activate_teams_channel
                tenant, app = os.environ.get('RULELEDGER_TEAMS_TENANT_ID'), os.environ.get('RULELEDGER_TEAMS_BOT_APP_ID')
                secret = os.environ.get('RULELEDGER_TEAMS_APP_SECRET')
                try:
                    token = EntraApplicationToken(tenant_id=tenant, client_id=app, secret_provider=lambda: secret, enabled=bool(secret))
                    result = activate_teams_channel(conn, organization_id=org, workspace_id=args.workspace, request_id=args.request,
                                                    tenant_id=tenant, token_source=token)
                except Exception as exc:
                    raise AdminRejected(f'Teams channel activation failed: {exc}'[:300]) from None
                print(f"Activated: connection {result['connection_id']}, {result['channel_kind']} channel, "
                      f"{result['members']} members in your organization can see what it brings in.")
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


def _data_command(conn, org, args):
    import json
    from datetime import UTC, datetime
    from pathlib import Path
    from ruleledger.persistence import audit_export, erasure
    try:
        if args.command in ('purge-source', 'erase-person'):
            if not args.yes:
                print('This cannot be undone. Re-run with --yes to proceed.', file=sys.stderr)
                return 2
            common = dict(organization_id=org, requested_by=args.by, approved_by=args.approved_by, reason=args.reason, reference=args.reference)
            if args.command == 'purge-source':
                result = erasure.purge_source(conn, source_id=args.source, revision_ids=args.revision, **common)
            else:
                result = erasure.erase_person(conn, principal_id=args.principal, **common)
            print(json.dumps(result, indent=2))
        elif args.command == 'delete-objects':
            import boto3
            from ruleledger.ingestion.evidence_objects import S3ObjectDeleter
            print(json.dumps(erasure.delete_objects(conn, organization_id=org, deleter=S3ObjectDeleter(boto3.client('s3')))))
        elif args.command == 'set-retention':
            erasure.set_retention(conn, organization_id=org, answer_days=args.answer_days, notification_days=args.notification_days,
                                  rejected_upload_days=args.rejected_upload_days, actor=args.by)
            print('Retention set.')
        elif args.command == 'apply-retention':
            print(json.dumps(erasure.apply_retention(conn, organization_id=org), default=str))
        else:
            since, until = (datetime.fromisoformat(v).replace(tzinfo=UTC) for v in (args.since, args.until))
            rows = audit_export.records(conn, organization_id=org, since=since, until=until)
            print(json.dumps(audit_export.write(rows, Path(args.out), organization_id=org, since=since, until=until), indent=2))
    except erasure.ErasureRejected as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
