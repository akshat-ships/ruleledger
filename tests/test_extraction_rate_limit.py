"""A per-minute AI limit makes extraction wait, never fail (M51). Before, it marked the document's rule finding failed."""

import os
from pathlib import Path
import unittest
from uuid import uuid4

try:
    from test_approval_chain import CHAT, OneRuleModel, PEOPLE
except ImportError:
    from tests.test_approval_chain import CHAT, OneRuleModel, PEOPLE


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class ExtractionRateLimitTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.ingestion.intake import process_one, register_revision
        from ruleledger.persistence.authorization import IdentityReference
        self.db = psycopg.connect(os.environ['RULELEDGER_TEST_DATABASE_URL'], autocommit=True)
        self.schema = 'ruleledger_test_' + uuid4().hex
        self.addCleanup(self.db.close)
        self.db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.db.execute, sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        self.db.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(self.schema)))
        for migration in sorted((Path(__file__).resolve().parents[1] / 'backend/migrations').glob('*.sql')):
            self.db.execute(migration.read_text())
        self.db.execute("INSERT INTO organizations VALUES ('a','A')")
        self.db.execute("INSERT INTO workspaces VALUES ('a','ap','Accounts payable')")
        for principal, role in PEOPLE.items():
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://id.example',%s,%s,true)", (principal, principal))
        self.owner = IdentityReference('https://id.example', 'owner')
        register_revision(self.db, organization_id='a', workspace_id='ap', source_id='chat', origin_uri='synthetic:chat',
                          revision_id='r1', media_type='application/json', payload=CHAT)
        self.assertTrue(process_one(self.db, 'a'))
        for principal in PEOPLE:
            self.db.execute("INSERT INTO revision_access_grants VALUES ('a','chat','r1',%s,now()+interval '1 day',NULL)", (principal,))

    def test_a_full_minute_waits_and_keeps_its_attempts(self):
        from ruleledger.ai.governance import Route
        from ruleledger.persistence.extraction_jobs import configure, discover, process_one as extract_one
        self.db.execute("INSERT INTO inference_budgets VALUES ('a',1000000,0)")  # no calls allowed this minute
        model = OneRuleModel()
        configure(self.db, organization_id='a', workspace_id='ap', identity=self.owner, model_id=model.model_id, enabled=True)
        discover(self.db, 'a')
        route = Route(model.model_id, 1000, 1000, 1, 1)
        self.assertTrue(extract_one(self.db, 'a', route=route, model=model))
        status, attempts, later = self.db.execute("""SELECT status,attempts,available_at>clock_timestamp()+interval '50 seconds'
            FROM extraction_jobs""").fetchone()
        self.assertEqual((status, attempts, later), ('queued', 0, True))  # waiting, not failed, and no attempt used up
        self.db.execute("UPDATE inference_budgets SET calls_per_minute=1000")
        self.db.execute("UPDATE extraction_jobs SET available_at=clock_timestamp()")
        while extract_one(self.db, 'a', route=route, model=model):
            pass
        self.assertEqual(self.db.execute('SELECT status FROM extraction_jobs').fetchone()[0], 'ready')


if __name__ == '__main__':
    unittest.main()
