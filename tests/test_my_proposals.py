"""My proposals (M49): whoever sent something in can follow it, and the changes made from it, to the end."""

import os
import unittest
from uuid import uuid4

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class MyProposalsTests(ChangeFixture, unittest.TestCase):
    def forward(self, who, text, key):
        from ruleledger.persistence.capture import forward_message
        return forward_message(self.db, **self.scope, identity=self.who[who], request_key=key, author_name='Rohan Mehta',
                               sent_at='2026-12-16T10:15:00Z', text=text, note='')

    def take_in(self, submission):
        """The owner takes it in, and (as screening and release would) it becomes the SOP source here."""
        from ruleledger.persistence.capture import decide_submission
        upload = decide_submission(self.db, **self.scope, identity=self.who['owner'], submission_id=submission, accept=True,
                                   rationale='Worth reviewing')['upload_id']
        self.db.execute('SET session_replication_role = replica')
        self.db.execute("""INSERT INTO quarantine_releases (organization_id,workspace_id,upload_id,receipt_id,released_by,source_id,revision_id,reviewer_access)
            VALUES ('a','ap',%s,'rc','owner','sop','r1',true)""", (upload,))
        self.db.execute("UPDATE quarantined_uploads SET status='released' WHERE id=%s", (upload,))
        self.db.execute('SET session_replication_role = DEFAULT')

    def change(self, statement):
        cid = str(uuid4())
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,submitted_at)
            VALUES ('a','ap',%s,%s,%s,now(),'owner',now())""", (cid, self.claim, statement))
        self.db.execute("INSERT INTO candidate_evidence VALUES ('a','ap',%s,'sop','r1','line:1')", (cid,))
        return cid

    def mine(self, who):
        from ruleledger.persistence.my_proposals import my_proposals
        return my_proposals(self.db, **self.scope, identity=self.who[who])

    def test_a_message_followed_from_sending_to_each_change(self):
        from ruleledger.persistence.capture import decide_submission
        from ruleledger.persistence.human_review import assign_candidate, decide_candidate, preview_candidate
        waiting = self.forward('ravi', 'Kestrel: two approvals above 2 lakh', 'teams:1')
        refused = self.forward('ravi', 'thanks all', 'teams:2')
        decide_submission(self.db, **self.scope, identity=self.who['owner'], submission_id=refused, accept=False, rationale='Not a rule')
        taken = self.forward('ravi', 'Northwind tolerance is 3% from Monday', 'teams:3')
        self.take_in(taken)
        self.publish('Northwind price tolerance is 3%.', 'r1', '2026-12-01')
        with_reviewer = self.change('Northwind price tolerance is 4%.')
        assign_candidate(self.db, **self.scope, identity=self.who['owner'], candidate_id=with_reviewer, reviewer_id='priya', rationale='route')
        rejected = self.change('Northwind price tolerance is 9%.')
        assign_candidate(self.db, **self.scope, identity=self.who['owner'], candidate_id=rejected, reviewer_id='priya', rationale='route')
        preview = preview_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=rejected)
        decide_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=rejected, decision_digest=preview['decision_digest'],
                         approve=False, rationale='The memo says 3%, not 9%.')
        unsent = self.change('Northwind price tolerance is 5%.')

        mine = self.mine('ravi')
        by_id = {item['id']: item for item in mine['sent']}
        self.assertEqual([i['id'] for i in mine['sent']], [taken, refused, waiting])  # newest first
        self.assertEqual((by_id[waiting]['kind'], by_id[waiting]['status']), ('message', 'waiting_owner'))
        self.assertEqual((by_id[refused]['status'], by_id[refused]['note'], by_id[refused]['decided_by_name']), ('not_taken', 'Not a rule', 'owner'))
        changes = {c['statement']: c for c in by_id[taken]['changes']}
        self.assertEqual(by_id[taken]['status'], 'read')
        self.assertEqual(changes['Northwind price tolerance is 3%.']['stage'], 'published')
        self.assertEqual((changes['Northwind price tolerance is 4%.']['stage'], changes['Northwind price tolerance is 4%.']['waiting_on']),
                         ('final_review', ['priya']))
        self.assertEqual((changes['Northwind price tolerance is 9%.']['stage'], changes['Northwind price tolerance is 9%.']['reason']),
                         ('not_approved', 'The memo says 3%, not 9%.'))
        self.assertEqual(changes['Northwind price tolerance is 5%.']['stage'], 'waiting_to_send')
        self.assertEqual(mine['changes'], [])  # ravi put no change forward himself
        # The owner sees the changes they put forward; the person who can't open the SOP sees no rule text.
        self.assertEqual({c['candidate_id'] for c in self.mine('owner')['changes']} >= {with_reviewer, rejected, unsent}, True)
        other = self.forward('arjun', 'Northwind tolerance again', 'teams:4')
        self.take_in(other)
        (item,) = self.mine('arjun')['sent']
        self.assertTrue(item['changes'])
        self.assertEqual({c['statement'] for c in item['changes']}, {None})
        self.assertEqual({c['stage'] for c in item['changes']}, {'published', 'final_review', 'not_approved', 'waiting_to_send'})

    def test_someone_elses_items_never_show_and_strangers_are_refused(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.my_proposals import my_proposals
        from ruleledger.persistence.publication import PublicationRejected
        self.forward('ravi', 'Kestrel: two approvals above 2 lakh', 'teams:1')
        self.assertEqual(self.mine('meena'), dict(days=90, sent=[], changes=[], unseen=0))
        with self.assertRaises(PublicationRejected):
            my_proposals(self.db, **self.scope, identity=IdentityReference('https://id.example', 'stranger'))


if __name__ == '__main__':
    unittest.main()
