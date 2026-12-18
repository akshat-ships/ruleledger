"""M53: the person who proposed something hears what happened to it, without the rule text or the reason leaving Ruleledger."""

import json
import os
import unittest

try:
    import test_my_proposals as _base_module
    from test_delivery import Recorder
except ImportError:  # pragma: no cover
    from tests import test_my_proposals as _base_module
    from tests.test_delivery import Recorder
_Base = _base_module.MyProposalsTests

APP = 'https://ruleledger.example.com'


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class ProposalUpdateTests(_Base):
    def setUp(self):
        super().setUp()
        self.db.execute("""INSERT INTO scim_users (organization_id,id,principal_id,user_name,display_name,source)
            VALUES ('a','u-o','owner','owner@contoso.example','Olivia Owner','directory'),('a','u-p','priya','priya@contoso.example','Priya Shah','directory')""")
        from ruleledger.persistence.delivery import set_contact
        set_contact(self.db, **self.scope, identity=self.who['owner'], principal_id='ravi', channel='email', address='ravi@example.com')

    def updates(self, who='ravi'):
        return self.db.execute("""SELECT event,subject_type,actor_id,actor_name FROM proposal_updates WHERE principal_id=%s
            ORDER BY created_at""", (who,)).fetchall()

    def deliver(self):
        from ruleledger.persistence.delivery import deliver_proposal_updates
        email = Recorder('email')
        return deliver_proposal_updates(self.db, 'a', senders={'email': email}, app_url=APP), email.sent

    def decide(self, candidate, approve, why):
        from ruleledger.persistence.human_review import assign_candidate, decide_candidate, preview_candidate
        assign_candidate(self.db, **self.scope, identity=self.who['owner'], candidate_id=candidate, reviewer_id='priya', rationale='route')
        preview = preview_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=candidate)
        decide_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=candidate, decision_digest=preview['decision_digest'],
                         approve=approve, rationale=why)

    def test_a_turned_down_message_reaches_its_sender_with_who_but_not_why(self):
        from ruleledger.persistence.capture import decide_submission
        refused = self.forward('ravi', 'Kestrel bank change: call them back first', 'teams:1')
        decide_submission(self.db, **self.scope, identity=self.who['owner'], submission_id=refused, accept=False,
                          rationale='Kestrel bank change rule already says call back')
        self.assertEqual(self.updates(), [('not_taken', 'submission', 'owner', 'Olivia Owner')])
        result, sent = self.deliver()
        self.assertEqual(result, {'sent': 1, 'suppressed': 0})
        [(address, content)] = sent
        self.assertEqual(address, 'ravi@example.com')
        self.assertRegex(content['subject'], r'^The message you sent on .+ was not taken in$')
        self.assertIn('not taken in by Olivia Owner', content['text'])
        self.assertIn('Their reason is in Ruleledger.', content['text'])
        self.assertEqual(content['link'], APP + '/capture?tab=sent')
        self.assertNotIn('call back', json.dumps(sent))  # neither the message nor the reason leaves
        self.assertNotIn('Kestrel', json.dumps(sent))
        self.assertEqual(self.deliver()[0], {'sent': 0, 'suppressed': 0})  # once

    def test_a_change_from_what_they_sent_reaches_the_sender_when_published_or_rejected(self):
        taken = self.forward('ravi', 'Northwind tolerance is 3% from Monday', 'teams:3')
        self.take_in(taken)
        self.assertEqual(self.updates(), [('taken_in', 'submission', 'owner', 'Olivia Owner')])
        self.publish('Northwind price tolerance is 3%.', 'r1', '2026-12-01')  # the fixture publishes without a reviewer step
        rejected = self.change('Northwind price tolerance is 9%.')
        self.decide(rejected, False, 'The memo says 3%, not 9%.')
        approved = self.change('Northwind price tolerance is 4%.')
        self.db.execute("UPDATE candidates SET valid_from='2027-01-01',replaces_version_id=(SELECT id FROM claim_versions WHERE retracted_at IS NULL) WHERE id=%s",
                        (approved,))
        self.decide(approved, True, 'Matches the memo.')
        # The fixture's publication also came from Ravi's message, so he hears about all three changes.
        self.assertEqual([u[0] for u in self.updates()], ['taken_in', 'published', 'not_approved', 'published'])
        self.assertEqual([u[0] for u in self.updates('owner')], ['published', 'not_approved', 'published'])
        self.assertEqual(self.updates('priya'), [])  # never told about their own decision
        _, sent = self.deliver()
        texts = [c['text'] for a, c in sent if a == 'ravi@example.com']
        self.assertEqual(len(texts), 4)
        self.assertIn('A rule change you proposed (Price tolerance: percent of line value) was not approved by Priya Shah.', texts[2])
        self.assertIn('was approved by Priya Shah and published.', texts[3])
        self.assertNotIn('9%', json.dumps(sent))
        self.assertNotIn('not 9%', json.dumps(sent))

    def test_the_rule_is_not_named_to_someone_who_lost_access_to_its_evidence(self):
        taken = self.forward('ravi', 'Northwind tolerance is 3% from Monday', 'teams:3')
        self.take_in(taken)
        rejected = self.change('Northwind price tolerance is 9%.')
        self.decide(rejected, False, 'No.')
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='ravi'")
        _, sent = self.deliver()
        last = sent[-1][1]
        self.assertEqual(last['subject'], 'Not approved: a rule change you proposed')
        self.assertNotIn('Price tolerance', last['text'])

    def test_someone_who_left_gets_nothing_and_in_app_people_get_no_email(self):
        from ruleledger.persistence.capture import decide_submission
        from ruleledger.persistence.delivery import set_preference
        one = self.forward('ravi', 'one', 'teams:1')
        two = self.forward('meena', 'two', 'teams:2')
        set_preference(self.db, **self.scope, identity=self.who['meena'], mode='in_app')
        for submission in (one, two):
            decide_submission(self.db, **self.scope, identity=self.who['owner'], submission_id=submission, accept=False, rationale='No')
        self.db.execute("UPDATE workspace_memberships SET active=false WHERE principal_id='ravi'")
        result, sent = self.deliver()
        self.assertEqual((result, sent), ({'sent': 1, 'suppressed': 1}, []))
        self.assertEqual(self.db.execute("SELECT channel FROM proposal_updates WHERE principal_id='meena'").fetchone(), ('in-app',))

    def test_digest_people_get_updates_in_their_digest(self):
        from ruleledger.persistence.capture import decide_submission
        from ruleledger.persistence.delivery import send_digests, set_preference
        set_preference(self.db, **self.scope, identity=self.who['ravi'], mode='daily_digest')
        decide_submission(self.db, **self.scope, identity=self.who['owner'], submission_id=self.forward('ravi', 'x', 'teams:1'),
                          accept=False, rationale='No')
        self.assertEqual(self.deliver(), ({'sent': 0, 'suppressed': 0}, []))  # waits for the digest
        email = Recorder('email')
        self.assertEqual(send_digests(self.db, 'a', senders={'email': email}, app_url=APP), 1)
        [(address, content)] = email.sent
        self.assertEqual((address, content['subject']), ('ravi@example.com', 'Ruleledger: 1 update(s) on what you sent'))
        self.assertIn('What happened to what you sent:', content['text'])
        self.assertEqual(self.db.execute("SELECT channel FROM proposal_updates").fetchone(), ('email-digest',))

    def test_what_you_sent_marks_news_until_seen(self):
        from ruleledger.persistence.capture import decide_submission
        from ruleledger.persistence.proposal_updates import mark_seen, unseen_count
        refused = self.forward('ravi', 'thanks all', 'teams:2')
        decide_submission(self.db, **self.scope, identity=self.who['owner'], submission_id=refused, accept=False, rationale='Not a rule')
        me = dict(**self.scope, identity=self.who['ravi'])
        self.assertEqual(unseen_count(self.db, **me), {'unseen': 1})
        mine = self.mine('ravi')
        self.assertEqual((mine['unseen'], mine['sent'][0]['new']), (1, True))
        self.assertEqual(mark_seen(self.db, **me), {'seen': 1})
        self.assertEqual(unseen_count(self.db, **me), {'unseen': 0})
        self.assertFalse(self.mine('ravi')['sent'][0]['new'])
        self.assertEqual(unseen_count(self.db, **self.scope, identity=self.who['meena']), {'unseen': 0})  # their own only

    def test_a_chain_rejection_tells_the_proposer(self):
        from ruleledger.persistence import proposal_updates
        rejected = self.change('Northwind price tolerance is 9%.')
        with self.db.cursor() as cur:
            proposal_updates.change_decided(cur, ('a', 'ap'), rejected, 'priya', False)
            proposal_updates.change_decided(cur, ('a', 'ap'), rejected, 'priya', False)  # idempotent
        self.assertEqual(self.updates('owner'), [('not_approved', 'change', 'priya', 'Priya Shah')])


# The base class's own tests run in test_my_proposals; don't run them twice here.
for _name in [n for n in dir(_Base) if n.startswith('test_') and n not in ProposalUpdateTests.__dict__]:
    setattr(ProposalUpdateTests, _name, None)
del _Base


if __name__ == '__main__':
    unittest.main()
