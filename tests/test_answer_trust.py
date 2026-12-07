"""Answer trust for owners: not-covered share, "not right" feedback by week, expert reply time (ADR-107)."""

from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import unittest
from uuid import uuid4

DB = os.environ.get('RULELEDGER_TEST_DATABASE_URL')
ISSUER = 'https://identity.example'
MONDAY = datetime(2026, 11, 30, 9, tzinfo=UTC)  # a Monday


def at(days, hours=0):
    return MONDAY + timedelta(days=days, hours=hours)


@unittest.skipUnless(DB, 'RULELEDGER_TEST_DATABASE_URL not set')
class AnswerTrustTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        self.db = psycopg.connect(DB, autocommit=True)
        self.addCleanup(self.db.close)
        schema = 'ruleledger_test_' + uuid4().hex
        self.db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        self.addCleanup(self.db.execute, sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
        self.db.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(schema)))
        for migration in sorted((Path(__file__).resolve().parents[1] / 'backend/migrations').glob('*.sql')):
            self.db.execute(migration.read_text())
        self.db.execute("INSERT INTO organizations VALUES ('a','A')")
        self.db.execute("INSERT INTO workspaces (organization_id,id,name) VALUES ('a','ap','AP')")
        self.db.execute("INSERT INTO principals VALUES ('a','owner',true),('a','clerk',true),('a','expert',true)")
        self.db.execute("""INSERT INTO workspace_memberships VALUES ('a','ap','owner','owner',true),('a','ap','clerk','employee',true),
            ('a','ap','expert','reviewer',true)""")
        self.db.execute(f"""INSERT INTO identity_bindings VALUES ('a','{ISSUER}','owner','owner',true),('a','{ISSUER}','clerk','clerk',true),
            ('a','{ISSUER}','expert','expert',true)""")

    def job(self, status, created, *, feedback=None, expert=None):
        job = str(uuid4())
        answered = status == 'answered'
        self.db.execute("""INSERT INTO answer_jobs (organization_id,workspace_id,id,principal_id,issuer,subject,request_key,question,valid_at,known_at,
            context,status,result,manifest,created_at,not_covered) VALUES ('a','ap',%s,'clerk',%s,'clerk',%s,'q',%s,%s,'{}',%s,%s,%s,%s,%s)""",
            (job, ISSUER, job, created, created, status, json.dumps({'status': 'model_verified'}) if answered else None,
             json.dumps({}) if answered else None, created, json.dumps({'reason': 'no rule'}) if status == 'needs_review' else None))
        if feedback is not None:
            self.db.execute("INSERT INTO answer_feedback VALUES ('a','ap',%s,%s,'clerk',%s,'web',%s)", (job, ISSUER, feedback, created + timedelta(minutes=5)))
        if expert is not None:
            asked, replied = expert
            self.db.execute("""INSERT INTO question_reviews (organization_id,workspace_id,job_id,reviewer_id,assigned_by,status,resolution,assigned_at,resolved_at)
                VALUES ('a','ap',%s,'expert','owner',%s,%s,%s,%s)""",
                (job, 'resolved' if replied else 'pending', 'Expert reply submitted' if replied else None, asked, replied))
        return job

    def who(self, subject):
        from ruleledger.persistence.authorization import IdentityReference
        return dict(organization_id='a', workspace_id='ap', identity=IdentityReference(ISSUER, subject))

    def test_owner_reads_not_covered_feedback_by_week_and_expert_waits(self):
        from ruleledger.persistence.answer_trust import answer_trust
        # Week 1: 4 answered, 1 rated not right of 3 rated; one not covered, expert replied after 6 hours.
        for day, feedback in ((0, True), (1, True), (2, False), (3, None)):
            self.job('answered', at(day), feedback=feedback)
        self.job('needs_review', at(1), expert=(at(1), at(1, 6)))
        # Week 2: 2 answered, both rated not right; one not covered still waiting for the expert; one failed.
        self.job('answered', at(7), feedback=False)
        self.job('answered', at(8), feedback=False)
        self.job('needs_review', at(8), expert=(at(8), None))
        self.job('failed', at(9))
        report = answer_trust(self.db, **self.who('owner'), days=30, now=at(10))
        self.assertEqual(report['answers'], {'answered': 6, 'not_covered': 2, 'failed': 1, 'not_covered_share': 0.25})
        self.assertEqual(report['feedback'], {'helpful': 2, 'not_right': 3, 'rated_share': 0.833, 'not_right_share': 0.6})
        self.assertEqual(report['experts'], {'replied': 1, 'median_hours': 6.0, 'p90_hours': 6.0, 'waiting': 1, 'oldest_waiting_hours': 48.0})
        recent = [w for w in report['weeks'] if w['answered']]
        self.assertEqual([(w['week_start'], w['answered'], w['not_right_share']) for w in recent],
                         [('2026-11-30', 4, 0.333), ('2026-12-07', 2, 1.0)])  # a rise a reviewer should look into

    def test_publications_are_counted_beside_the_week_they_landed(self):
        from ruleledger.persistence.answer_trust import answer_trust
        report = answer_trust(self.db, **self.who('owner'), days=14, now=at(10))
        self.assertTrue(all(w['published'] == 0 for w in report['weeks']))
        self.assertIsNone(report['feedback']['not_right_share'])  # nothing rated: no number, not zero
        self.assertIsNone(report['experts']['median_hours'])

    def test_only_owners_and_sensible_periods(self):
        from ruleledger.persistence.answer_trust import answer_trust
        from ruleledger.persistence.publication import PublicationRejected
        for who in ('clerk', 'expert'):
            with self.assertRaises(PublicationRejected):
                answer_trust(self.db, **self.who(who))
        for days in (0, 400, '30'):
            with self.assertRaises(ValueError):
                answer_trust(self.db, **self.who('owner'), days=days)


if __name__ == '__main__':
    unittest.main()
