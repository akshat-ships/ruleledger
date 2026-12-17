"""The Value page (M50): the funnel, the outcomes, and the pilot baseline compared with now."""

from datetime import date
import os
import unittest
from uuid import uuid4

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class ValueTests(ChangeFixture, unittest.TestCase):
    def seed(self):
        self.publish('Northwind price tolerance is 3%.', 'r1', '2026-12-01')
        self.db.execute('SET session_replication_role = replica')  # counts are what's tested, not the rows behind them
        for i, label in enumerate(['decision', 'proposal', 'practice', 'question', 'discussion', 'noise', 'noise', 'spoof']):
            self.db.execute("""INSERT INTO message_triage (organization_id,workspace_id,source_id,revision_id,unit,locators,label,method,prompt_version)
                VALUES ('a','ap','thread','r1',%s,ARRAY[%s],%s,'rule','v1')""", (f'm{i}', f'm{i}', label))
        version = self.db.execute('SELECT id FROM claim_versions').fetchone()[0]
        self.db.execute("""INSERT INTO knowledge_findings (organization_id,workspace_id,id,kind,version_id,reason)
            VALUES ('a','ap','f1','value_disagreement',%s,'differs'),('a','ap','f2','outdated_source',%s,'superseded')""", (version, version))
        for i, status in enumerate(['answered'] * 6 + ['needs_review'] * 2):
            job = str(uuid4())
            stub = '{}' if status == 'answered' else None
            self.db.execute("""INSERT INTO answer_jobs (organization_id,workspace_id,id,principal_id,issuer,subject,request_key,question,valid_at,known_at,context,status,
                result,manifest) VALUES ('a','ap',%s,'ravi','https://id.example','ravi',%s,'q',now(),now(),'{}',%s,%s,%s)""", (job, job, status, stub, stub))
            if status == 'needs_review':
                self.db.execute("INSERT INTO question_reviews (organization_id,workspace_id,job_id,reviewer_id,assigned_by) VALUES ('a','ap',%s,'priya','ravi')", (job,))
            elif i < 4:
                self.db.execute("INSERT INTO answer_feedback (organization_id,workspace_id,job_id,issuer,subject,helpful,channel) VALUES ('a','ap',%s,'x','ravi',%s,'web')",
                                (job, i < 3))
        self.db.execute('SET session_replication_role = DEFAULT')

    def report(self, days=7):
        from ruleledger.persistence.value import value_report
        return value_report(self.db, **self.scope, identity=self.who['owner'], days=days)

    def test_the_funnel_and_outcomes_count_what_happened(self):
        self.seed()
        report = self.report()
        self.assertEqual({k: report['funnel'][k] for k in ('messages_read', 'set_aside_as_noise', 'possible_changes', 'questions_in_chat',
                                                           'sent_for_review', 'approved_live', 'not_approved', 'conflicts_flagged', 'outdated_flagged')},
                         dict(messages_read=8, set_aside_as_noise=3, possible_changes=3, questions_in_chat=1, sent_for_review=1,
                              approved_live=1, not_approved=0, conflicts_flagged=1, outdated_flagged=1))
        out = report['outcomes']
        self.assertEqual((out['answered_from_rules'], out['not_covered'], out['sent_to_experts'], out['rated_helpful'], out['rated_not_right'],
                          out['helpful_share']), (6, 2, 2, 3, 1, 0.75))
        self.assertEqual(out['published_with_timeline'], 1)

    def test_the_baseline_is_compared_with_what_ruleledger_measures(self):
        from ruleledger.persistence.value import set_baseline
        self.seed()
        base = dict(**self.scope, identity=self.who['owner'], measured_on=date(2026, 11, 1))
        set_baseline(self.db, **base, metric='lookup_minutes', before=12, basis='Timed 20 lookups in the AP channel')
        set_baseline(self.db, **base, metric='expert_questions_per_week', before=10, basis='Counted questions to the controller for 2 weeks')
        set_baseline(self.db, **base, metric='rework_per_month', before=14, basis='Rework log, October',
                     now_value=5, now_measured_on=date(2026, 12, 15))
        rows = {r['metric']: r for r in self.report()['comparison']}
        lookup = rows['lookup_minutes']
        self.assertEqual((lookup['before'], lookup['now'], lookup['estimate']['hours_saved']), (12.0, None, 1.2))  # 6 answers × 12 min
        self.assertIn('Not measured inside Ruleledger', lookup['now_note'])
        experts = rows['expert_questions_per_week']
        self.assertEqual((experts['before'], experts['now'], experts['now_source'], experts['change']), (10.0, 2.0, 'ruleledger', -8.0))
        rework = rows['rework_per_month']
        self.assertEqual((rework['now'], rework['now_source'], rework['change']), (5.0, 'owner', -9.0))
        self.assertIsNone(rows['decision_to_live_days']['before'])  # not recorded: nothing to compare
        self.assertEqual(self.db.execute("SELECT count(*) FROM governance_audit WHERE action='set_value_baseline'").fetchone()[0], 3)

    def test_baselines_are_owner_only_and_honest(self):
        from ruleledger.persistence.publication import PublicationRejected
        from ruleledger.persistence.value import BaselineRejected, set_baseline, value_report
        base = dict(**self.scope, identity=self.who['owner'], measured_on=date(2026, 11, 1), basis='Timed')
        for bad, why in ((dict(metric='lookup_minutes', before=5, now_value=2, now_measured_on=date(2026, 12, 1)), 'measures this one itself'),
                         (dict(metric='rework_per_month', before=5, now_value=2, now_measured_on=date(2026, 10, 1)), 'after the baseline'),
                         (dict(metric='rework_per_month', before=-1), 'between 0'),
                         (dict(metric='happiness', before=1), 'Unknown')):
            with self.subTest(why=why), self.assertRaisesRegex(BaselineRejected, why):
                set_baseline(self.db, **base, **bad)
        with self.assertRaises(PublicationRejected):
            set_baseline(self.db, **dict(base, identity=self.who['priya']), metric='lookup_minutes', before=5)
        with self.assertRaises(PublicationRejected):
            value_report(self.db, **self.scope, identity=self.who['ravi'])


if __name__ == '__main__':
    unittest.main()
