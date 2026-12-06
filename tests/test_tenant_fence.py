"""Every tenant table has row-level security with an organization fence (guards against a table being added without one)."""

import os
from pathlib import Path
import unittest
from uuid import uuid4

GLOBAL = {'organizations'}  # the tenant list itself: no organization_id column


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class TenantFenceTests(unittest.TestCase):
    def test_every_tenant_table_is_fenced(self):
        import psycopg
        from psycopg import sql
        db = psycopg.connect(os.environ['RULELEDGER_TEST_DATABASE_URL'], autocommit=True)
        self.addCleanup(db.close)
        schema = 'ruleledger_test_' + uuid4().hex
        db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        self.addCleanup(db.execute, sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
        db.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(schema)))
        for migration in sorted((Path(__file__).resolve().parents[1] / 'backend/migrations').glob('*.sql')):
            db.execute(migration.read_text())
        tables = db.execute("""SELECT c.relname, c.relrowsecurity,
                EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid=c.oid AND a.attname='organization_id' AND NOT a.attisdropped),
                EXISTS (SELECT 1 FROM pg_policies p WHERE p.schemaname=%s AND p.tablename=c.relname AND p.permissive='PERMISSIVE'
                        AND (coalesce(p.qual,'') || coalesce(p.with_check,'')) LIKE '%%ruleledger.organization_id%%')
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s AND c.relkind='r' ORDER BY 1""",
                            (schema, schema)).fetchall()
        self.assertGreater(len(tables), 90)
        unfenced = [name for name, rls, has_org, fenced in tables if name not in GLOBAL and not (rls and has_org and fenced)]
        self.assertEqual(unfenced, [])
