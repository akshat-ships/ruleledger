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
