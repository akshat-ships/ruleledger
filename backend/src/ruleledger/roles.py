"""Least-privilege database roles: one grant plan for synthetic staging and production (ADR-110).

Each kind of role gets exactly the tables and columns its code uses, read from the same contracts the services check
at start-up, so provisioning and checking cannot drift apart. `apply` resets a role to its plan (re-running is safe),
`verify` logs in as the role and proves its start-up check and the tenant fence. Passwords are never printed or
stored here.
"""

from dataclasses import dataclass
import secrets

KINDS = ('read', 'answer_api', 'governance', 'release', 'screening', 'scim', 'administration', 'worker')

# Tables the workers write; they also get an organization-fenced write policy per worker role.
WORKER_TABLES = ('source_resources', 'source_revisions', 'workspace_sources', 'revision_payloads', 'ingestion_jobs', 'canonical_blocks',
                 'extraction_runs', 'extraction_proposals', 'change_cases', 'extraction_jobs', 'connector_connections', 'connector_resources',
                 'connector_changes', 'connector_schedules', 'revision_access_grants', 'inference_budgets', 'inference_usage', 'answer_jobs',
                 'claim_embeddings', 'revision_metadata', 'source_version_proposals', 'knowledge_findings', 'capability_calculations',
                 'message_triage', 'notifications', 'change_fanout', 'document_edit_drafts', 'edit_draft_scans', 'candidate_step_alerts',
                 'approval_links', 'extraction_drops', 'teams_meetings', 'proposal_updates',
                 'connector_attachments')
WORKER_READ = ('extraction_policies', 'source_authority', 'claim_catalog', 'workspace_capabilities', 'capability_bindings', 'entities',
               'entity_aliases', 'change_subscriptions', 'topic_policies', 'knowledge_topics', 'publications', 'claim_versions',
               'version_evidence', 'principal_contacts', 'notification_preferences', 'workspaces', 'candidates', 'approval_chains',
               'approval_chain_steps', 'approval_chain_members', 'candidate_chains', 'candidate_approval_votes',
               'candidate_approval_delegations', 'external_approvers', 'source_audiences', 'candidate_step_members',
               'connection_sender_filters', 'knowledge_submissions',
               # Which submission a released source came from, to tell its sender that no rule was found in it (M58).
               'quarantine_releases',
               # Where a change's evidence is, to check before naming its rule in an update to the proposer (M53); never content.
               'candidate_evidence')


@dataclass(frozen=True)
class Grant:
    action: str            # SELECT | INSERT | UPDATE | DELETE
    tables: tuple
    columns: tuple | None = None


def _from_contract(select, insert, update, delete=()):
    plan = [Grant('SELECT', tuple(select))]
    for action, grants in (('INSERT', insert), ('UPDATE', update)):
        plan += [Grant(action, (table,), tuple(columns)) for table, columns in grants.items()]
    if delete:
        plan.append(Grant('DELETE', tuple(delete)))
    return plan


def plan(kind):
    """The grants for one kind of role, from the code's own contracts."""
    from ruleledger.api import database as api
    if kind == 'read':
        return [Grant('SELECT', api.READ_TABLES)]
    if kind == 'answer_api':
        return [Grant('SELECT', (*api.READ_TABLES, 'answer_jobs', 'teams_replies', 'answer_feedback', 'teams_conversations')),
                Grant('INSERT', ('answer_jobs',), api._REQUEST_COLUMNS),
                Grant('INSERT', ('teams_replies',), api.TEAMS_REPLY_COLUMNS),
                Grant('INSERT', ('teams_conversations',), api.TEAMS_CONVERSATION_COLUMNS),
                Grant('UPDATE', ('teams_conversations',), api.TEAMS_CONVERSATION_UPDATE),
                Grant('INSERT', ('answer_feedback',), api.FEEDBACK_COLUMNS),
                Grant('UPDATE', ('answer_feedback',), api.FEEDBACK_UPDATE_COLUMNS)]
    if kind == 'governance':
        from ruleledger.api import governance_database as c
        return _from_contract(c.TABLES, c.INSERT, c.UPDATE)
    if kind == 'release':
        from ruleledger.api import release_database as c
        return _from_contract(c.TABLES, c.INSERT, c.UPDATE)
    if kind == 'screening':
        from ruleledger.ingestion import screening_cli as c
        return _from_contract(c.TABLES, c.INSERT, c.UPDATE)
    if kind == 'scim':
        from ruleledger.api import scim_database as c
        return _from_contract(c.TABLES, c.INSERT, c.UPDATE, c.DELETE)
    if kind == 'administration':
        from ruleledger.api import administration as c
        return ([Grant('SELECT', c.READ)] + [Grant('SELECT', (t,), tuple(cols)) for t, cols in c.SELECT_ONLY.items()]
                + _from_contract((), c.INSERT, c.UPDATE)[1:])
    if kind == 'worker':
        return ([Grant('SELECT', tuple(sorted(set(WORKER_TABLES) | set(api.READ_TABLES) | set(WORKER_READ)))),
                # Answer citations name an upload by its title; never the content (ADR-109).
                Grant('SELECT', ('quarantined_uploads',), ('organization_id', 'workspace_id', 'id', 'title')),
                Grant('UPDATE', ('candidate_step_alerts',), ('delivered_at', 'delivered_to')),
                Grant('UPDATE', ('approval_links',), ('revoked_at',)),
                # A meeting's transcript becomes a submission the owner decides (M45); the worker can add one, never decide it.
                Grant('INSERT', ('knowledge_submissions',), ('organization_id', 'workspace_id', 'id', 'kind', 'author_id', 'title', 'payload')),
                Grant('UPDATE', ('notification_preferences',), ('last_digest_at',)),
                Grant('SELECT', ('teams_replies', 'teams_conversations')),
                Grant('UPDATE', ('teams_replies',), api.TEAMS_WORKER_COLUMNS),
                # Connector grant persistence needs consent metadata, never credential references.
                Grant('SELECT', ('connector_activations',), ('organization_id', 'connection_id', 'broker_registration_id')),
                Grant('SELECT', ('microsoft_employee_consents',), ('organization_id', 'registration_id', 'subject', 'revoked_at', 'expires_at')),
                Grant('INSERT', tuple(t for t in WORKER_TABLES if t != 'inference_budgets')),
                Grant('UPDATE', tuple(t for t in WORKER_TABLES if t not in ('claim_embeddings', 'inference_budgets')))]
                + [Grant('UPDATE', (t,), ('organization_id',)) for t in ('identity_bindings', 'principals', 'workspace_memberships',
                                                                          'extraction_policies', 'inference_budgets')])
    raise ValueError(f'Unknown role kind: {kind}')


MEMBERSHIPS = {'scim': ('ruleledger_provisioning',), 'administration': ('ruleledger_provisioning',)}


def apply(conn, name, kind, *, password=None, schema='public'):
    """Create or reset `name` to exactly the plan for `kind`. The connection must be the migration (owner) role."""
    from psycopg import sql
    if kind not in KINDS:
        raise ValueError(f'Unknown role kind: {kind}')
    ident = sql.Identifier(name)
    if not conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (name,)).fetchone():
        conn.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE').format(ident))
    # Managed PostgreSQL (RDS) has no true superuser: naming SUPERUSER or BYPASSRLS in ALTER ROLE is refused even to
    # restate the default. Check those two instead, and fail closed if either is somehow set.
    superuser, bypass = conn.execute('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=%s', (name,)).fetchone()
    if superuser or bypass:
        raise RuntimeError(f'Role {name} has SUPERUSER or BYPASSRLS; only a database superuser can remove it')
    conn.execute(sql.SQL('ALTER ROLE {} LOGIN NOCREATEDB NOCREATEROLE').format(ident))
    if password is not None:
        if not isinstance(password, str) or len(password) < 24:
            raise ValueError('Role passwords must be at least 24 characters')
        conn.execute(sql.SQL('ALTER ROLE {} PASSWORD {}').format(ident, sql.Literal(password)))
    # Start from nothing so a re-run removes anything granted by hand.
    conn.execute(sql.SQL('REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}').format(sql.Identifier(schema), ident))
    conn.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(schema), ident))
    for grant in plan(kind):
        cols = sql.SQL(' ({})').format(sql.SQL(',').join(map(sql.Identifier, grant.columns))) if grant.columns else sql.SQL('')
        conn.execute(sql.SQL('GRANT {}{} ON {} TO {}').format(sql.SQL(grant.action), cols, sql.SQL(',').join(map(sql.Identifier, grant.tables)), ident))
    for group in MEMBERSHIPS.get(kind, ()):
        conn.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier(group), ident))
    if kind == 'worker':
        _worker_policies(conn, name)


def _worker_policies(conn, name):
    """Workers write through an organization fence of their own; extraction policies stay read-only for them."""
    from psycopg import sql
    policy = f'worker_scope_{name}'[:63]
    for table in (*WORKER_TABLES, 'extraction_policies'):
        conn.execute(sql.SQL('ALTER TABLE {} ENABLE ROW LEVEL SECURITY').format(sql.Identifier(table)))
        if conn.execute("SELECT 1 FROM pg_policies WHERE schemaname=current_schema() AND tablename=%s AND policyname=%s", (table, policy)).fetchone():
            continue
        check = sql.SQL('false') if table == 'extraction_policies' else sql.SQL("organization_id=current_setting('ruleledger.organization_id',true)")
        conn.execute(sql.SQL("CREATE POLICY {} ON {} TO {} USING (organization_id=current_setting('ruleledger.organization_id',true)) WITH CHECK ({})")
                     .format(sql.Identifier(policy), sql.Identifier(table), sql.Identifier(name), check))


def _start_up_check(conn, kind, organization_id):
    """The same check the service runs before it serves anything."""
    from ruleledger.api import database as api
    if kind == 'read':
        for name in api.READ_TABLES:
            if not conn.execute('SELECT row_security_active(%s::regclass)', (name,)).fetchone()[0]:
                raise RuntimeError('Database role does not enforce required row security')
        if conn.execute("SELECT bool_or(has_any_column_privilege(t,'INSERT') OR has_any_column_privilege(t,'UPDATE') OR has_table_privilege(t,'DELETE,TRUNCATE')) FROM unnest(%s::text[]) t",
                        (list(api.READ_TABLES),)).fetchone()[0]:
            raise RuntimeError('Read role can write')
    elif kind == 'answer_api':
        api.check_answer_role(conn)
    elif kind == 'governance':
        from ruleledger.api.governance_database import check_governance_role
        check_governance_role(conn)
    elif kind == 'release':
        from ruleledger.api.release_database import check_release_role
        check_release_role(conn)
    elif kind == 'screening':
        from ruleledger.ingestion.screening_cli import check_screening_role
        check_screening_role(conn)
    elif kind == 'scim':
        from ruleledger.api.scim_database import check_scim_role
        check_scim_role(conn)
    elif kind == 'administration':
        from ruleledger.api.administration import check_administration_role
        check_administration_role(conn)
    elif kind == 'worker':
        role = conn.execute('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user').fetchone()
        if role is None or any(role):
            raise RuntimeError('Privileged worker database role rejected')
        if conn.execute('''SELECT EXISTS (SELECT 1 FROM pg_class c WHERE c.relkind='r' AND c.relrowsecurity
                AND c.relnamespace=to_regnamespace(current_schema()) AND has_table_privilege(c.oid,'SELECT')
                AND NOT row_security_active(c.oid))''').fetchone()[0]:
            raise RuntimeError('Worker database role bypasses row security')


def verify(url, kind, *, organization_id):
    """Log in as the role; run its start-up check; prove that another organization's rows are invisible to it.

    Counts only: no row is read or returned. Returns evidence without secrets.
    """
    import psycopg
    from psycopg import sql
    stranger = 'verify-' + secrets.token_hex(8)
    with psycopg.connect(url, autocommit=True, connect_timeout=10) as conn:
        user, version = conn.execute('SELECT current_user, current_setting(\'server_version\')').fetchone()
        flags = conn.execute('SELECT rolsuper,rolbypassrls,rolcreaterole,rolcreatedb FROM pg_roles WHERE rolname=current_user').fetchone()
        if any(flags):
            raise RuntimeError(f'{user}: privileged role')
        with conn.transaction():
            conn.execute("SELECT set_config('ruleledger.organization_id',%s,true)", (organization_id,))
            _start_up_check(conn, kind, organization_id)
        with conn.transaction():
            conn.execute('SET TRANSACTION READ ONLY')
            conn.execute("SELECT set_config('ruleledger.organization_id',%s,true)", (stranger,))
            tables = [t for (t,) in conn.execute("""SELECT c.relname FROM pg_class c JOIN pg_attribute a ON a.attrelid=c.oid AND a.attname='organization_id'
                WHERE c.relkind='r' AND c.relnamespace=to_regnamespace(current_schema())
                  AND CASE WHEN c.relkind='r' THEN has_column_privilege(c.oid,a.attnum,'SELECT') ELSE false END ORDER BY 1""").fetchall()]
            leaked = []
            for table in tables:
                if conn.execute(sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier(table))).fetchone()[0]:
                    leaked.append(table)
        if leaked:
            raise RuntimeError(f'{user}: rows of another organization visible in {", ".join(leaked)}')
    return {'role': user, 'kind': kind, 'start_up_check': 'passed', 'tables_fenced': len(tables), 'server_version': version}
