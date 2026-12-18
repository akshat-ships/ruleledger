"""Review targets, overdue queue and the append-only governance audit export."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
import unittest
from uuid import uuid4

from ruleledger.domain.review_targets import DEFAULT_TZ, add_working_days

IST = DEFAULT_TZ


class WorkingDayTests(unittest.TestCase):
    def test_weekends_do_not_count(self):
        friday = datetime(2026, 11, 27, 17, 0, tzinfo=IST)
        self.assertEqual(add_working_days(friday, 1), datetime(2026, 11, 30, 17, 0, tzinfo=IST))  # Monday
        self.assertEqual(add_working_days(friday, 3), datetime(2026, 12, 2, 17, 0, tzinfo=IST))
        saturday = datetime(2026, 11, 28, 11, 0, tzinfo=IST)
        self.assertEqual(add_working_days(saturday, 1), datetime(2026, 12, 1, 9, 0, tzinfo=IST))  # clock starts Monday 09:00
        with self.assertRaises(ValueError):
            add_working_days(datetime(2026, 11, 27), 1)


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class OperationsDatabaseTests(unittest.TestCase):
    STATEMENT = 'Confidential synthetic rule text that must not leave through the audit export'

    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.capabilities import enable_capability
        from ruleledger.persistence.catalog import register_catalog_claim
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
        people = (('owner', 'owner'), ('head', 'owner'), ('priya', 'reviewer'), ('ravi', 'reviewer'))
        for principal, role in people:
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://id.example',%s,%s,true)", (principal, principal))
        self.db.execute("INSERT INTO source_resources VALUES ('a','sop','synthetic:sop')")
        self.db.execute("INSERT INTO source_revisions VALUES ('a','sop','r1',repeat('a',64),now())")
        self.db.execute("INSERT INTO workspace_sources VALUES ('a','ap','sop')")
        for principal, _ in people:
            self.db.execute("INSERT INTO revision_access_grants VALUES ('a','sop','r1',%s,now()+interval '1 day',NULL)", (principal,))
        self.who = {p: IdentityReference('https://id.example', p) for p, _ in people}
        self.scope = dict(organization_id='a', workspace_id='ap')
        self.start = self.db.execute('SELECT clock_timestamp()').fetchone()[0]
        enable_capability(self.db, **self.scope, identity=self.who['owner'], capability='ap')
        claim = dict(**self.scope, owner_id='owner', applicability={})
        self.bank = register_catalog_claim(self.db, topic='Vendor bank details', label='verification', **claim)
        self.price = register_catalog_claim(self.db, topic='Price tolerance', label='percent of line', **claim)

    def candidate(self, claim):
        cid = str(uuid4())
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,submitted_at)
            VALUES ('a','ap',%s,%s,%s,'2026-04-01','owner',now())""", (cid, claim, self.STATEMENT))
        self.db.execute("INSERT INTO candidate_evidence VALUES ('a','ap',%s,'sop','r1','line:1')", (cid,))
        return cid

    def assign(self, cid, reviewer):
        from ruleledger.persistence.human_review import assign_candidate
        assign_candidate(self.db, **self.scope, identity=self.who['owner'], candidate_id=cid, reviewer_id=reviewer, rationale='route')

    def test_audit_log_is_append_only(self):
        import psycopg
        for statement in ('UPDATE governance_audit SET action=%s', 'DELETE FROM governance_audit WHERE action<>%s'):
            with self.subTest(statement=statement), self.assertRaisesRegex(psycopg.errors.RaiseException, 'append-only'):
                self.db.execute(statement, ('tampered',))

    def test_export_covers_admin_changes_reviews_and_publications_without_rule_text(self):
        from ruleledger.persistence.entities import create_entity
        from ruleledger.persistence.human_review import decide_candidate, preview_candidate
        from ruleledger.persistence.publication import PublicationRejected
        from ruleledger.persistence.review_operations import OperationsUnavailable, export_audit, set_review_targets
        from ruleledger.persistence.review_policy import grant_topic_owner, set_topic_risk
        owner = dict(**self.scope, identity=self.who['owner'])
        set_topic_risk(self.db, **owner, topic='Price tolerance', risk='normal', rationale='Low value')
        grant_topic_owner(self.db, **owner, topic='Vendor bank details', applicability='*', principal_id='priya')
        create_entity(self.db, **owner, kind='client', canonical_name='Northwind', aliases=['NW'])
        set_review_targets(self.db, **owner, high_risk_days=1, normal_days=2)
        cid = self.candidate(self.bank)
        self.assign(cid, 'priya')
        preview = preview_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=cid)
        decide_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=cid,
                         decision_digest=preview['decision_digest'], approve=True, rationale='Verified with vendor')
        end = self.db.execute('SELECT clock_timestamp()').fetchone()[0] + timedelta(seconds=1)
        rows = export_audit(self.db, **owner, since=self.start, until=end)
        actions = [(r['stream'], r['action']) for r in rows]
        for expected in (('governance', 'enable_capability'), ('governance', 'register_claim'), ('governance', 'set_topic_risk'),
                         ('governance', 'grant_topic_owner'), ('governance', 'create_entity'), ('governance', 'set_review_targets'),
                         ('review', 'assigned'), ('review', 'approved'), ('publication', 'publish')):
            self.assertIn(expected, actions)
        self.assertEqual([r['recorded_at'] for r in rows], sorted(r['recorded_at'] for r in rows))
        self.assertNotIn(self.STATEMENT, json.dumps(rows, default=str))
        again = export_audit(self.db, **owner, since=self.start, until=end + timedelta(days=1))
        self.assertEqual([r['details']['rows'] for r in again if r['action'] == 'export_audit'], [len(rows)])  # the export is audited
        with self.assertRaises(PublicationRejected):
            export_audit(self.db, **self.scope, identity=self.who['priya'], since=self.start, until=end)
        with self.assertRaises(OperationsUnavailable):
            export_audit(self.db, **owner, since=end, until=self.start)
        with self.assertRaises(OperationsUnavailable):
            export_audit(self.db, **owner, since=self.start, until=end, limit=2)

    def test_queue_marks_overdue_by_risk_and_respects_access(self):
        from ruleledger.persistence.review_operations import review_queue, set_review_targets
        from ruleledger.persistence.review_policy import grant_topic_owner
        grant_topic_owner(self.db, **self.scope, identity=self.who['owner'], topic='Vendor bank details', applicability='*', principal_id='priya')
        bank, price = self.candidate(self.bank), self.candidate(self.price)
        self.assign(bank, 'priya')
        self.assign(price, 'ravi')
        later = add_working_days(self.db.execute('SELECT clock_timestamp()').fetchone()[0], 2)
        queue = {q['candidate_id']: q for q in review_queue(self.db, **self.scope, identity=self.who['owner'], now=later)}
        self.assertEqual((queue[bank]['risk'], queue[bank]['overdue']), ('high', True))  # 1 working day target
        self.assertEqual((queue[price]['risk'], queue[price]['overdue']), ('normal', False))  # 3 working days target
        self.assertEqual(list(queue[bank]), ['candidate_id', 'topic', 'rule', 'reviewer_id', 'risk', 'requires', 'reviewer_allowed', 'assigned_at',
                                             'due_at', 'overdue', 'waiting_hours', 'reviewer_name'])  # names only, no statements
        set_review_targets(self.db, **self.scope, identity=self.who['owner'], high_risk_days=1, normal_days=1)
        self.assertTrue(all(q['overdue'] for q in review_queue(self.db, **self.scope, identity=self.who['owner'], now=later)))
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='head'")
        self.assertEqual(review_queue(self.db, **self.scope, identity=self.who['head'], now=later), [])


if __name__ == '__main__':
    unittest.main()
