"""Change feed, subscriptions, answer recall, send-time permission checks and acknowledgements (M6 gate)."""

import json
import os
from pathlib import Path
import unittest
from uuid import uuid4


class ChangeFixture:
    """Workspace with owner, reviewer and employees, one catalog claim, and helpers to publish and answer."""

    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.persistence.authorization import IdentityReference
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
        self.people = {'owner': 'owner', 'priya': 'reviewer', 'ravi': 'employee', 'meena': 'employee', 'arjun': 'employee'}
        for principal, role in self.people.items():
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://id.example',%s,%s,true)", (principal, principal))
        self.db.execute("INSERT INTO source_resources VALUES ('a','sop','synthetic:sop')")
        for rev in ('r1', 'r2'):
            self.db.execute("INSERT INTO source_revisions VALUES ('a','sop',%s,repeat('a',64),now())", (rev,))
        self.db.execute("INSERT INTO workspace_sources VALUES ('a','ap','sop')")
        for principal in self.people:
            if principal != 'arjun':  # arjun never had access to the SOP
                for rev in ('r1', 'r2'):
                    self.db.execute("INSERT INTO revision_access_grants VALUES ('a','sop',%s,%s,now()+interval '1 day',NULL)", (rev, principal))
        self.who = {p: IdentityReference('https://id.example', p) for p in self.people}
        self.scope = dict(organization_id='a', workspace_id='ap')
        self.claim = register_catalog_claim(self.db, **self.scope, owner_id='owner', topic='Price tolerance', label='percent of line value', applicability={})

    def publish(self, statement, revision, valid_from, replaces=None):
        from ruleledger.persistence.human_review import assign_candidate, decide_candidate, preview_candidate
        cid = str(uuid4())
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,submitted_at,replaces_version_id)
            VALUES ('a','ap',%s,%s,%s,%s,'owner',now(),%s)""", (cid, self.claim, statement, valid_from, replaces))
        self.db.execute("INSERT INTO candidate_evidence VALUES ('a','ap',%s,'sop',%s,'line:1')", (cid, revision))
        assign_candidate(self.db, **self.scope, identity=self.who['owner'], candidate_id=cid, reviewer_id='priya', rationale='route')
        preview = preview_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=cid)
        decide_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=cid, decision_digest=preview['decision_digest'],
                         approve=True, rationale='Checked')
        return self.db.execute('SELECT p.id,v.id FROM publications p JOIN claim_versions v ON v.publication_id=p.id WHERE p.candidate_id=%s', (cid,)).fetchone()

    def answer(self, principal, question, manifest, as_of_past=False):
        jid = str(uuid4())
        self.db.execute("""INSERT INTO answer_jobs (organization_id,workspace_id,id,principal_id,issuer,subject,request_key,question,valid_at,known_at,context,
            status,result,manifest) VALUES ('a','ap',%s,%s,'https://id.example',%s,%s,%s,CASE WHEN %s THEN now()-interval '90 days' ELSE now() END,now(),'{}',
            'answered','{}',%s::jsonb)""", (jid, principal, principal, jid, question, as_of_past, json.dumps(manifest)))
        return jid



@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class ChangeDistributionTests(ChangeFixture, unittest.TestCase):
    def test_change_reaches_subscribed_authorized_users_and_recalls_answers(self):
        from ruleledger.persistence.changes import ChangeUnavailable, acknowledge, acknowledgement_report, change_feed, deliver, fan_out, my_notifications, subscribe, unsubscribe
        first, first_version = self.publish('Price tolerance is 1% of line value.', 'r1', '2026-01-01')
        self.assertEqual(fan_out(self.db, 'a'), 1)  # nobody subscribed yet: nothing to send
        self.assertEqual(self.db.execute('SELECT count(*) FROM notifications').fetchone()[0], 0)
        for person in ('ravi', 'meena', 'arjun', 'owner'):
            subscribe(self.db, **self.scope, identity=self.who[person])
        unsubscribe(self.db, **self.scope, identity=self.who['owner'])  # the owner hears about it only through recall
        subscribe(self.db, **self.scope, identity=self.who['priya'], topic='Price tolerance')
        with self.assertRaises(ValueError):
            subscribe(self.db, **self.scope, identity=self.who['ravi'], topic='Unknown topic')
        relied = self.answer('owner', 'What is the price tolerance?', [{'claim_id': self.claim, 'digest': 'x'}])
        self.answer('meena', 'What was the tolerance in 2025?', [{'claim_id': self.claim, 'digest': 'x'}], as_of_past=True)
        self.answer('ravi', 'Price check', [{'version_id': first_version, 'kind': 'calculation'}])
        change, version = self.publish('Price tolerance is 2% of line value.', 'r2', '2026-05-01', replaces=first_version)
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='meena' AND revision_id='r2'")  # lost access before fan-out
        self.assertEqual(fan_out(self.db, 'a'), 1)
        rows = set(self.db.execute('SELECT principal_id,kind FROM notifications WHERE publication_id=%s', (change,)).fetchall())
        self.assertEqual(rows, {('ravi', 'change'), ('priya', 'change'), ('owner', 'recall'), ('ravi', 'recall')})  # not arjun, not meena
        self.assertEqual(fan_out(self.db, 'a'), 0)  # once per change
        feed = change_feed(self.db, **self.scope, identity=self.who['ravi'])
        self.assertEqual((feed[0]['kind'], feed[0]['previous_statement'], feed[0]['statement'], feed[0]['approved_by']),
                         ('changed', 'Price tolerance is 1% of line value.', 'Price tolerance is 2% of line value.', 'priya'))
        self.assertEqual(change_feed(self.db, **self.scope, identity=self.who['arjun']), [])
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='ravi' AND revision_id='r1'")
        self.assertTrue(change_feed(self.db, **self.scope, identity=self.who['ravi'])[0]['previous_hidden'])  # old wording withheld
        self.db.execute("UPDATE workspace_memberships SET active=false WHERE principal_id='priya'")  # left between fan-out and delivery
        outbox = []
        result = deliver(self.db, 'a', lambda principal, kind, message: outbox.append((principal, kind, message)) or 'test')
        self.assertEqual(result, {'sent': 3, 'suppressed': 1})
        self.assertEqual(sorted((p, k) for p, k, _ in outbox), [('owner', 'recall'), ('ravi', 'change'), ('ravi', 'recall')])
        recall = next(m for p, k, m in outbox if p == 'owner')
        self.assertEqual((recall['your_question'], recall['statement']), ('What is the price tolerance?', 'Price tolerance is 2% of line value.'))
        self.assertEqual(deliver(self.db, 'a', lambda *a: self.fail('sent twice')), {'sent': 0, 'suppressed': 0})
        self.assertEqual([n['notification_kind'] for n in my_notifications(self.db, **self.scope, identity=self.who['owner'])], ['recall'])
        acknowledge(self.db, **self.scope, identity=self.who['ravi'], change_id=change)
        with self.assertRaises(ChangeUnavailable):
            acknowledge(self.db, **self.scope, identity=self.who['arjun'], change_id=change)
        report = acknowledgement_report(self.db, **self.scope, identity=self.who['owner'], change_id=change)
        self.assertEqual((report['notified'], report['acknowledged'], report['outstanding']), (3, 1, ['owner']))  # priya no longer has access
        self.assertTrue(next(p for p in report['people'] if p['principal_id'] == 'owner')['relied_on_it'])
        with self.assertRaises(ChangeUnavailable):
            acknowledgement_report(self.db, **self.scope, identity=self.who['ravi'], change_id=change)
        self.assertEqual(relied, self.db.execute("SELECT answer_job_id FROM notifications WHERE principal_id='owner'").fetchone()[0])

    def test_the_owner_sees_whether_a_change_landed(self):
        from ruleledger.persistence.changes import acknowledgement_report, fan_out, subscribe
        first, first_version = self.publish('Price tolerance is 1% of line value.', 'r1', '2026-01-01')
        fan_out(self.db, 'a')
        subscribe(self.db, **self.scope, identity=self.who['ravi'])
        for n in range(2):  # two questions answered from the old rule in the days before the change
            self.answer('owner' if n == 0 else 'ravi', f'Tolerance? {n}', [{'claim_id': self.claim, 'digest': 'x'}])
        self.db.execute("UPDATE answer_jobs SET created_at=now()-interval '3 days'")
        change, version = self.publish('Price tolerance is 2% of line value.', 'r2', '2026-05-01', replaces=first_version)
        self.assertEqual(fan_out(self.db, 'a'), 1)
        report = acknowledgement_report(self.db, **self.scope, identity=self.who['owner'], change_id=change)
        landing = report['landing']
        self.assertEqual((landing['questions_before'], landing['questions_since'], landing['relied'], landing['asked_again_count']), (2, 0, 2, 0))
        self.assertLessEqual(landing['days_since'], 0.1)
        # Ravi asks again and gets the current rule; three more questions follow from others.
        self.answer('ravi', 'Tolerance now?', [{'version_id': version, 'digest': 'y'}])
        for n in range(3):
            self.answer('meena', f'Tolerance again {n}', [{'claim_id': self.claim, 'digest': 'z'}])
        self.answer('arjun', 'Unrelated', [{'claim_id': 'another-claim', 'digest': 'q'}])
        report = acknowledgement_report(self.db, **self.scope, identity=self.who['owner'], change_id=change)
        landing = report['landing']
        self.assertEqual((landing['questions_before'], landing['questions_since'], landing['asked_again_count']), (2, 4, 1))
        people = {p['principal_id']: p for p in report['people']}
        self.assertIsNotNone(people['ravi']['asked_again_at'])
        self.assertIsNone(people['owner']['asked_again_at'])  # relied on the old rule and has not asked since

    def test_failed_send_stays_pending_and_high_risk_is_reported(self):
        from ruleledger.persistence.changes import change_feed, deliver, fan_out, subscribe
        from ruleledger.persistence.review_policy import grant_topic_owner, set_topic_risk
        set_topic_risk(self.db, **self.scope, identity=self.who['owner'], topic='Price tolerance', risk='high', rationale='Payments')
        grant_topic_owner(self.db, **self.scope, identity=self.who['owner'], topic='Price tolerance', applicability='*', principal_id='priya')
        subscribe(self.db, **self.scope, identity=self.who['ravi'])
        self.publish('Price tolerance is 1% of line value.', 'r1', '2026-01-01')
        fan_out(self.db, 'a')
        self.assertEqual(change_feed(self.db, **self.scope, identity=self.who['ravi'])[0]['risk'], 'high')

        def broken(*args):
            raise RuntimeError('Teams unavailable')
        self.assertEqual(deliver(self.db, 'a', broken), {'sent': 0, 'suppressed': 0})
        self.assertEqual(self.db.execute("SELECT status FROM notifications").fetchone()[0], 'pending')
        self.assertEqual(deliver(self.db, 'a', lambda *a: 'email'), {'sent': 1, 'suppressed': 0})


if __name__ == '__main__':
    unittest.main()
