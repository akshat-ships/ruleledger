"""Restricted release service database role; independent from governance and workers."""

from contextlib import contextmanager

import psycopg


INSERT={
    'source_resources':('organization_id','id','origin_uri'),
    'workspace_sources':('organization_id','workspace_id','source_id'),
    'source_revisions':('organization_id','source_id','id','content_sha256','received_at'),
    'revision_payloads':('organization_id','source_id','revision_id','media_type','payload','object_bucket','object_key','object_version','object_size'),
    'ingestion_jobs':('organization_id','source_id','revision_id'),
    'revision_access_grants':('organization_id','source_id','revision_id','principal_id','expires_at'),
    'quarantine_releases':('organization_id','workspace_id','upload_id','receipt_id','released_by','source_id','revision_id','reviewer_access'),
}
UPDATE={name:('organization_id',) for name in ('identity_bindings','principals','workspace_memberships','source_resources')}
UPDATE['quarantined_uploads']=('status',)
TABLES=tuple(sorted(set(INSERT)|set(UPDATE)|{'quarantine_reviews','quarantine_review_decisions','quarantine_scan_receipts'}))


def check_release_role(conn):
    role=conn.execute('SELECT rolsuper,rolbypassrls,rolcreaterole,rolcreatedb FROM pg_roles WHERE rolname=current_user').fetchone()
    if role is None or any(role):
        raise RuntimeError('Privileged release role rejected')
    tables=conn.execute('SELECT tablename FROM pg_tables WHERE schemaname=current_schema()').fetchall()
    for (table,) in tables:
        if table in TABLES and not conn.execute('SELECT row_security_active(%s::regclass)',(table,)).fetchone()[0]:
            raise RuntimeError('Release role must enforce row security')
        if conn.execute("SELECT has_table_privilege(%s,'DELETE,TRUNCATE')",(table,)).fetchone()[0]:
            raise RuntimeError('Release role has excessive privileges')
        columns=conn.execute("""SELECT attname,has_column_privilege(attrelid,attnum,'INSERT'),has_column_privilege(attrelid,attnum,'UPDATE')
            FROM pg_attribute WHERE attrelid=%s::regclass AND attnum>0 AND NOT attisdropped""",(table,)).fetchall()
        if {name for name,ins,_ in columns if ins}!=set(INSERT.get(table,())) or {name for name,_,upd in columns if upd}!=set(UPDATE.get(table,())):
            raise RuntimeError('Release role privileges do not match contract')
        if conn.execute("SELECT has_any_column_privilege(%s,'SELECT')",(table,)).fetchone()[0]!=(table in TABLES):
            raise RuntimeError('Release role read scope does not match contract')
    if not set(TABLES)<=set(t[0] for t in tables):
        raise RuntimeError('Release schema unavailable')


@contextmanager
def release_connection(settings):
    if not settings.release_database_url:
        raise RuntimeError('Release API disabled')
    with psycopg.connect(settings.release_database_url,connect_timeout=5,autocommit=True) as conn:
        conn.execute("SELECT set_config('ruleledger.organization_id',%s,false)",(settings.organization_id,))
        conn.execute("SELECT set_config('statement_timeout','5000',false)")
        check_release_role(conn)
        yield conn
