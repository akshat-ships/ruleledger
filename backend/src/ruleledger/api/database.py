"""Fresh read-only transactions with organization-scoped database policies."""

from contextlib import contextmanager

import psycopg


READ_TABLES = ('claim_versions', 'claims', 'identity_bindings', 'principals',
               'workspace_memberships', 'version_evidence', 'revision_access_grants')


@contextmanager
def read_connection(settings):
    with psycopg.connect(settings.database_url, connect_timeout=5, autocommit=True) as conn:
        with conn.transaction():
            conn.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ ONLY')
            conn.execute("SELECT set_config('ruleledger.organization_id', %s, true)", (settings.organization_id,))
            conn.execute("SELECT set_config('statement_timeout', '5000', true)")
            for name in READ_TABLES:
                if not conn.execute('SELECT row_security_active(%s::regclass)', (name,)).fetchone()[0]:
                    raise RuntimeError('Database role does not enforce required row security')
            yield conn


_REQUEST_COLUMNS=('organization_id','workspace_id','id','principal_id','issuer','subject','request_key','question','valid_at','known_at','context')
_WORKER_COLUMNS=('status','attempts','available_at','lease_token','lease_until','result','manifest','created_at')
# The asker's own Teams reply target and answer feedback (same identity fence as answer_jobs).
TEAMS_REPLY_COLUMNS=('organization_id','workspace_id','job_id','issuer','subject','service_url','conversation_id','reply_to_id')
TEAMS_WORKER_COLUMNS=('status','attempts','available_at','settled_at')
TEAMS_CONVERSATION_COLUMNS=('organization_id','issuer','subject','service_url','conversation_id')
TEAMS_CONVERSATION_UPDATE=('service_url','conversation_id','updated_at')
FEEDBACK_COLUMNS=('organization_id','workspace_id','job_id','issuer','subject','helpful','channel')
FEEDBACK_UPDATE_COLUMNS=('helpful','channel','recorded_at')


def check_answer_role(conn):
    for name in (*READ_TABLES,'answer_jobs'):
        if not conn.execute('SELECT row_security_active(%s::regclass)',(name,)).fetchone()[0]:
            raise RuntimeError('Database role does not enforce required row security')
        if conn.execute("SELECT has_any_column_privilege(%s,'UPDATE') OR has_table_privilege(%s,'DELETE,TRUNCATE')",(name,name)).fetchone()[0]:
            raise RuntimeError('Answer API role has excessive privileges')
    for name in READ_TABLES:
        if conn.execute("SELECT has_any_column_privilege(%s,'INSERT')",(name,)).fetchone()[0]:
            raise RuntimeError('Answer API role has excessive privileges')
    for column in _WORKER_COLUMNS:
        if conn.execute("SELECT has_column_privilege('answer_jobs',%s,'INSERT')",(column,)).fetchone()[0]:
            raise RuntimeError('Answer API role can write worker state')
    for column in _REQUEST_COLUMNS:
        if not conn.execute("SELECT has_column_privilege('answer_jobs',%s,'INSERT')",(column,)).fetchone()[0]:
            raise RuntimeError('Answer API role lacks request insertion privilege')
    for name in ('teams_replies','answer_feedback','teams_conversations'):
        if not conn.execute('SELECT row_security_active(%s::regclass)',(name,)).fetchone()[0]:
            raise RuntimeError('Database role does not enforce required row security')
        if conn.execute("SELECT has_table_privilege(%s,'DELETE,TRUNCATE')",(name,)).fetchone()[0]:
            raise RuntimeError('Answer API role has excessive privileges')
    for column in TEAMS_WORKER_COLUMNS:
        if conn.execute("SELECT has_column_privilege('teams_replies',%s,'INSERT,UPDATE')",(column,)).fetchone()[0]:
            raise RuntimeError('Answer API role can write Teams delivery state')


@contextmanager
def answer_connection(settings,identity,*,write):
    if not settings.answer_database_url:
        raise RuntimeError('Answer API disabled')
    with psycopg.connect(settings.answer_database_url,connect_timeout=5,autocommit=True) as conn:
        conn.execute("SELECT set_config('ruleledger.organization_id',%s,false)",(settings.organization_id,))
        conn.execute("SELECT set_config('ruleledger.request_issuer',%s,false)",(identity.issuer,))
        conn.execute("SELECT set_config('ruleledger.request_subject',%s,false)",(identity.subject,))
        conn.execute("SELECT set_config('statement_timeout','5000',false)")
        check_answer_role(conn)
        if not write:
            conn.execute('SET default_transaction_read_only=on')
        yield conn
