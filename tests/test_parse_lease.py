"""Parse jobs keep their lease while they work, and lose it when they stop (ADR-104).

Unit tests cover the ceiling; database tests use a fresh temporary schema and a short lease.
"""

import os
from pathlib import Path
import threading
import time
import unittest
from unittest import mock
from uuid import uuid4

from ruleledger.ingestion import intake
from ruleledger.ingestion.blocks import ParseReviewRequired

DB = os.environ.get('RULELEDGER_TEST_DATABASE_URL')
SHORT = 3  # seconds; renewal every second


class CeilingTests(unittest.TestCase):
    def test_ceiling_grows_with_size_and_is_capped(self):
        self.assertEqual(intake.parse_ceiling(0), 120)
        self.assertEqual(intake.parse_ceiling(4 * 1024 * 1024), 360)
        self.assertEqual(intake.parse_ceiling(1024 * 1024 * 1024), intake.MAX_PARSE_SECONDS)


@unittest.skipUnless(DB, 'RULELEDGER_TEST_DATABASE_URL not set')
class ParseLeaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        self.schema = 'ruleledger_test_' + uuid4().hex
        self.db = psycopg.connect(DB, autocommit=True)
        self.addCleanup(self.db.close)
        self.db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.db.execute, sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        self.db.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(self.schema)))
        for migration in sorted((Path(__file__).resolve().parents[1] / 'backend/migrations').glob('*.sql')):
            self.db.execute(migration.read_text())
        self.db.execute("INSERT INTO organizations VALUES ('a','A')")
        self.db.execute("INSERT INTO workspaces VALUES ('a','ap','AP')")
        intake.register_revision(self.db, organization_id='a', workspace_id='ap', source_id='manual:big', origin_uri='manual:big',
                                 revision_id='r1', media_type='text/plain', payload=b'Price tolerance is 2% of line value.\n')
        self.db.execute("UPDATE ingestion_jobs SET available_at=clock_timestamp()")
        patcher = mock.patch.object(intake, 'LEASE_SECONDS', SHORT)
        patcher.start()
        self.addCleanup(patcher.stop)

    def other_worker(self):
        import psycopg
        from psycopg import sql
        conn = psycopg.connect(DB, autocommit=True)
        self.addCleanup(conn.close)
        conn.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(self.schema)))
        return conn

    def job(self):
        return self.db.execute("SELECT status,attempts,error_code FROM ingestion_jobs WHERE source_id='manual:big'").fetchone()

    def test_a_parse_longer_than_the_lease_finishes_once_and_is_never_reclaimed(self):
        other, stolen = self.other_worker(), []
        real = intake.parse_document

        def slow(payload, media_type, ocr=None):
            for _ in range(int(SHORT * 2.5)):  # well past one lease
                time.sleep(1)
                stolen.append(intake.claim_job(other, 'a'))
            return real(payload, media_type, ocr=ocr)

        with mock.patch.object(intake, 'parse_document', slow):
            self.assertTrue(intake.process_one(self.db, 'a'))
        self.assertEqual(stolen, [None] * len(stolen))
        self.assertEqual(self.job(), ('parsed', 1, None))
        self.assertEqual(self.db.execute("SELECT count(*) FROM canonical_blocks WHERE source_id='manual:big'").fetchone()[0], 1)

    def test_a_killed_worker_is_recovered_by_another(self):
        lease = intake.claim_job(self.db, 'a')  # this worker "dies": it never renews or finishes
        self.assertIsNotNone(lease)
        other = self.other_worker()
        self.assertIsNone(intake.claim_job(other, 'a'))
        time.sleep(SHORT + 0.5)
        self.assertTrue(intake.process_one(other, 'a'))
        self.assertEqual(self.job(), ('parsed', 2, None))  # the lost attempt and the real one
        self.assertFalse(intake.finish_job(self.db, lease, blocks=()))  # the dead worker's late finish is fenced

    def test_a_lost_lease_stops_renewal_and_writes_nothing(self):
        lease = intake.claim_job(self.db, 'a')
        self.db.execute("UPDATE ingestion_jobs SET lease_token=%s", (str(uuid4()),))  # someone else owns it now
        self.assertFalse(intake.renew_lease(self.db, lease))
        beat = intake._Heartbeat(self.db, lease, 60)
        with beat:
            time.sleep(SHORT / 3 + 0.5)
        self.assertTrue(beat.lost)
        self.assertFalse(intake.finish_job(self.db, lease, blocks=intake.parse_document(b'x\n', 'text/plain')))
        self.assertEqual(self.db.execute("SELECT count(*) FROM canonical_blocks").fetchone()[0], 0)

    def test_renewal_stops_at_the_ceiling_so_a_hung_parser_loses_the_job(self):
        lease = intake.claim_job(self.db, 'a')
        beat = intake._Heartbeat(self.db, lease, 1.5)
        with beat:
            time.sleep(SHORT + 2)
        self.assertFalse(beat.lost)
        self.assertLessEqual(beat.renewals, 1)
        self.assertIsNotNone(intake.claim_job(self.other_worker(), 'a'))  # the lease lapsed after the ceiling

    def test_unparseable_and_failing_documents_keep_their_outcomes(self):
        with mock.patch.object(intake, 'parse_document', side_effect=ParseReviewRequired('scan')):
            self.assertTrue(intake.process_one(self.db, 'a'))
        self.assertEqual(self.job(), ('needs_review', 1, 'parse_review_required'))
        self.db.execute("UPDATE ingestion_jobs SET status='queued',attempts=0,error_code=NULL,available_at=clock_timestamp()")
        with mock.patch.object(intake, 'parse_document', side_effect=ValueError('broken')):
            for _ in range(3):
                self.db.execute("UPDATE ingestion_jobs SET available_at=clock_timestamp()")
                self.assertTrue(intake.process_one(self.db, 'a'))
        self.assertEqual(self.job(), ('failed', 3, 'processing_error'))

    def test_renewal_thread_never_outlives_the_parse(self):
        before = {t.name for t in threading.enumerate()}
        self.assertTrue(intake.process_one(self.db, 'a'))
        self.assertNotIn('lease-heartbeat', {t.name for t in threading.enumerate()} - before)


if __name__ == '__main__':
    unittest.main()


@unittest.skipUnless(DB, 'RULELEDGER_TEST_DATABASE_URL not set')
class WorkerRoleTests(unittest.TestCase):
    """The worker refuses a role that skips row security, such as the table owner (RLS is not forced)."""

    def test_table_owner_is_refused_and_a_granted_role_is_accepted(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import conninfo_to_dict, make_conninfo
        from ruleledger.worker import postgres_factory
        admin = psycopg.connect(DB, autocommit=True)
        self.addCleanup(admin.close)
        suffix = uuid4().hex[:10]
        owner, reader, schema, password = f'rl_owner_{suffix}', f'rl_worker_{suffix}', f'ruleledger_test_{suffix}', uuid4().hex
        for role in (owner, reader):
            admin.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}').format(sql.Identifier(role), sql.Literal(password)))
        self.addCleanup(admin.execute, sql.SQL('DROP ROLE {}, {}').format(sql.Identifier(owner), sql.Identifier(reader)))
        admin.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        self.addCleanup(admin.execute, sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
        admin.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(schema)))
        for migration in sorted((Path(__file__).resolve().parents[1] / 'backend/migrations').glob('*.sql')):
            admin.execute(migration.read_text())
        for (table,) in admin.execute("SELECT tablename FROM pg_tables WHERE schemaname=%s", (schema,)).fetchall():
            admin.execute(sql.SQL('ALTER TABLE {}.{} OWNER TO {}').format(sql.Identifier(schema), sql.Identifier(table), sql.Identifier(owner)))
        admin.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(schema), sql.Identifier(owner)))
        admin.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(schema), sql.Identifier(reader)))
        admin.execute(sql.SQL('GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}').format(sql.Identifier(schema), sql.Identifier(reader)))
        base = conninfo_to_dict(DB)

        def url(role):
            return make_conninfo(**{**base, 'user': role, 'password': password, 'options': f'-csearch_path={schema}'})
        with self.assertRaisesRegex(RuntimeError, 'bypasses row security'):
            with postgres_factory(url(owner), 'a')():
                pass
        with postgres_factory(url(reader), 'a')() as conn:  # not the owner: row security applies, accepted
            self.assertEqual(conn.execute('SELECT current_user').fetchone()[0], reader)
