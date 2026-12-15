"""Least-privilege database role for SCIM provisioning.

It may create and retire people, their identity bindings, contacts and memberships, and the SCIM user and
group records. It cannot read or change knowledge, answers or evidence, and cannot delete anything except
group-membership links.
"""

from contextlib import contextmanager

import psycopg

TABLES = ('principals', 'identity_bindings', 'workspace_memberships', 'principal_contacts',
          'scim_users', 'scim_groups', 'scim_group_members', 'group_role_mappings', 'identity_audit', 'principal_suspensions',
          'directory_groups', 'directory_sync_runs')
INSERT = {
    'principals': ('organization_id', 'id', 'active'),
    'identity_bindings': ('organization_id', 'issuer', 'subject', 'principal_id', 'active'),
    'workspace_memberships': ('organization_id', 'workspace_id', 'principal_id', 'role', 'active'),
    'principal_contacts': ('organization_id', 'principal_id', 'channel', 'address', 'active', 'set_by'),
    'scim_users': ('organization_id', 'id', 'principal_id', 'user_name', 'external_id', 'display_name', 'given_name', 'family_name', 'email', 'active',
                   'department', 'job_title', 'source', 'synced_at'),
    'scim_groups': ('organization_id', 'id', 'display_name', 'external_id', 'source'),
    'scim_group_members': ('organization_id', 'group_id', 'user_id'),
    'identity_audit': ('organization_id', 'id', 'actor', 'action', 'subject_type', 'subject_id', 'details'),
    'directory_sync_runs': ('organization_id', 'id', 'trigger', 'actor'),
}
UPDATE = {
    'principals': ('active',),
    'identity_bindings': ('principal_id', 'active'),
    'workspace_memberships': ('role', 'active'),
    'principal_contacts': ('address', 'active', 'set_by', 'set_at'),
    'scim_users': ('user_name', 'external_id', 'display_name', 'given_name', 'family_name', 'email', 'active', 'version', 'updated_at', 'deleted_at',
                   'department', 'job_title', 'manager_user_id', 'source', 'synced_at'),
    'scim_groups': ('display_name', 'external_id', 'version', 'updated_at', 'deleted_at'),
    'directory_sync_runs': ('status', 'error', 'finished_at', 'users_seen', 'users_added', 'users_updated', 'users_retired', 'groups_synced'),
}
DELETE = ('scim_group_members',)
FORBIDDEN = ('claim_versions', 'claims', 'version_evidence', 'canonical_blocks', 'answer_jobs', 'revision_access_grants', 'publications',
             'group_role_mappings', 'directory_groups')  # role mappings and chosen groups are set by an administrator, not by Entra


def check_scim_role(conn):
    role = conn.execute('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user').fetchone()
    if role is None or any(role):
        raise RuntimeError('Privileged SCIM database role rejected')
    if not conn.execute("SELECT pg_has_role(current_user,'ruleledger_provisioning','MEMBER')").fetchone()[0]:
        raise RuntimeError('SCIM role must be a member of ruleledger_provisioning')
    for name in TABLES:
        if not conn.execute("SELECT has_table_privilege(%s,'SELECT')", (name,)).fetchone()[0]:
            raise RuntimeError('SCIM role cannot read a required table; apply the grants in scim_database')  # e.g. after an upgrade
        if not conn.execute('SELECT row_security_active(%s::regclass)', (name,)).fetchone()[0]:
            raise RuntimeError('Database role does not enforce required row security')
    for name in FORBIDDEN:
        if conn.execute("SELECT has_any_column_privilege(%s,'INSERT,UPDATE') OR has_table_privilege(%s,'DELETE,TRUNCATE')", (name, name)).fetchone()[0]:
            raise RuntimeError('SCIM role has excessive privileges')
    for name in TABLES:
        if name not in DELETE and conn.execute("SELECT has_table_privilege(%s,'DELETE,TRUNCATE')", (name,)).fetchone()[0]:
            raise RuntimeError('SCIM role has excessive privileges')


@contextmanager
def scim_connection(settings):
    with psycopg.connect(settings.scim_database_url, connect_timeout=5, autocommit=True) as conn:
        conn.execute("SELECT set_config('ruleledger.organization_id',%s,false)", (settings.organization_id,))
        conn.execute("SELECT set_config('statement_timeout','10000',false)")
        check_scim_role(conn)
        yield conn
