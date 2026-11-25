"""Opt-in tests against a dedicated, empty disposable PostgreSQL database.

Do not set RULELEDGER_TEST_DATABASE_URL to any existing application database.
The test uses a fresh temporary schema inside the dedicated test database.
"""

import os
from pathlib import Path
import unittest
from uuid import uuid4

from ruleledger.persistence.publication import PublicationRejected, publish_candidate


@unittest.skipUnless(os.environ.get("RULELEDGER_TEST_DATABASE_URL"), "isolated PostgreSQL not configured")
class PublicationTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql

        self.db = psycopg.connect(os.environ["RULELEDGER_TEST_DATABASE_URL"], autocommit=True)
        self.schema = "ruleledger_test_" + uuid4().hex
        self.addCleanup(self.db.close)
        self.db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.addCleanup(self.db.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))
        self.db.execute(sql.SQL("SET search_path TO {}, public").format(sql.Identifier(self.schema)))
        migration = Path(__file__).resolve().parents[1] / "backend/migrations/0001_foundation.sql"
        self.db.execute(migration.read_text())
        self.db.execute("INSERT INTO organizations VALUES ('a','A'),('b','B')")
        self.db.execute("INSERT INTO workspaces VALUES ('a','admissions','Admissions'),('a','finance','Finance'),('b','admissions','Admissions')")
        self.db.execute("INSERT INTO principals VALUES ('a','submitter',true),('a','owner',true),('a','employee',true),('b','owner',true)")
        self.db.execute("INSERT INTO workspace_memberships VALUES ('a','admissions','owner','owner',true),('a','admissions','employee','employee',true),('a','admissions','submitter','reviewer',true),('a','finance','owner','owner',true),('b','admissions','owner','owner',true)")
        self.db.execute("INSERT INTO source_resources VALUES ('a','policy','synthetic:policy'),('b','policy','synthetic:other')")
        self.db.execute("INSERT INTO source_revisions VALUES ('a','policy','v1',repeat('a',64),now()),('b','policy','v2',repeat('b',64),now())")
        self.db.execute("INSERT INTO workspace_sources VALUES ('a','admissions','policy')")
        self.db.execute("INSERT INTO claims VALUES ('a','admissions','deadline','{}')")
        self._candidate('c1')

    def _candidate(self, candidate_id, evidence=True):
        self.db.execute("""INSERT INTO candidates VALUES ('a','admissions',%s,'deadline','deadline is November 30',
                        '2026-11-01T00:00:00Z',NULL,'submitter',now())""", (candidate_id,))
        if evidence:
            self.db.execute("INSERT INTO candidate_evidence VALUES ('a','admissions',%s,'policy','v1','section 2')", (candidate_id,))

    def _publish(self, candidate_id='c1', reviewer_id='owner', workspace_id='admissions', organization_id='a'):
        return publish_candidate(self.db, organization_id=organization_id, workspace_id=workspace_id,
                                 candidate_id=candidate_id, reviewer_id=reviewer_id)

    def test_published_evidence_and_idempotency(self):
        publication = self._publish()
        self.assertEqual(self._publish(), publication)
        self.assertEqual(self.db.execute("SELECT count(*) FROM claim_versions").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT revision_id, locator FROM version_evidence").fetchone(), ('v1','section 2'))

    def test_review_is_scoped_and_independent(self):
        for args in ({'reviewer_id':'submitter'}, {'reviewer_id':'employee'}, {'workspace_id':'finance'}, {'organization_id':'b'}):
            with self.subTest(args=args), self.assertRaises(PublicationRejected):
                self._publish(**args)
        self.db.execute("UPDATE principals SET active=false WHERE organization_id='a' AND id='owner'")
        with self.assertRaises(PublicationRejected):
            self._publish()
        self.assertEqual(self.db.execute("SELECT count(*) FROM publications").fetchone()[0], 0)

    def test_missing_evidence_rejected(self):
        self._candidate('c2', evidence=False)
        with self.assertRaises(PublicationRejected):
            self._publish('c2')

    def test_overlap_rolls_back(self):
        from psycopg.errors import ExclusionViolation
        self._publish()
        self._candidate('c2')
        with self.assertRaises(ExclusionViolation):
            self._publish('c2')
        self.assertEqual(self.db.execute("SELECT count(*) FROM publications").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM version_evidence").fetchone()[0], 1)
