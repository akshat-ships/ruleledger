"""M58: the sender hears when nothing in what they sent became a rule, and when it backed a rule already in force."""

import json
import os
import unittest

try:
    import test_extraction_rate_limit as _base  # the module, so its own test isn't collected here again
    from test_approval_chain import OneRuleModel
except ImportError:  # pragma: no cover
    from tests import test_extraction_rate_limit as _base
    from tests.test_approval_chain import OneRuleModel


class NoRuleModel(OneRuleModel):
    """Reads the message and finds nothing in it."""

    def complete(self, system, document):
        from ruleledger.ai.gateway import ModelReply
        from ruleledger.domain.triage import SYSTEM
        if system == SYSTEM:
            return super().complete(system, document)
        return ModelReply('[]', 1, 1)


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class NothingFoundTests(_base.ExtractionRateLimitTests):
    test_a_full_minute_waits_and_keeps_its_attempts = None  # inherited setup only

    def sent_by_ravi(self):
        """Ravi forwards a message; the owner takes it in and (as screening and release would) it becomes the chat source."""
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.capture import decide_submission, forward_message
        sid = forward_message(self.db, organization_id='a', workspace_id='ap', identity=IdentityReference('https://id.example', 'ravi'),
                              request_key='teams:1', author_name='Ravi', sent_at='2026-12-16T10:15:00Z', text='thanks all, see you Monday', note='')
        upload = decide_submission(self.db, organization_id='a', workspace_id='ap', identity=self.owner, submission_id=sid, accept=True,
                                   rationale='Have a look')['upload_id']
        self.db.execute('SET session_replication_role = replica')
        self.db.execute("""INSERT INTO quarantine_releases (organization_id,workspace_id,upload_id,receipt_id,released_by,source_id,revision_id,reviewer_access)
            VALUES ('a','ap',%s,'rc','owner','chat','r1',true)""", (upload,))
        self.db.execute('SET session_replication_role = DEFAULT')
        return sid

    def extract(self, model):
        from ruleledger.ai.governance import Route
        from ruleledger.persistence.extraction_jobs import configure, discover, process_one
        self.db.execute("INSERT INTO inference_budgets VALUES ('a',1000000,1000)")
        configure(self.db, organization_id='a', workspace_id='ap', identity=self.owner, model_id=model.model_id, enabled=True)
        discover(self.db, 'a')
        route = Route(model.model_id, 1000, 1000, 1, 1)
        while process_one(self.db, 'a', route=route, model=model):
            pass
        self.assertEqual(self.db.execute('SELECT status FROM extraction_jobs').fetchone()[0], 'ready')

    def updates(self):
        return self.db.execute("SELECT event,subject_id,actor_id,actor_name FROM proposal_updates WHERE principal_id='ravi' ORDER BY created_at").fetchall()

    def mine(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.my_proposals import my_proposals
        return my_proposals(self.db, organization_id='a', workspace_id='ap', identity=IdentityReference('https://id.example', 'ravi'))

    def test_nothing_found_reaches_the_sender_once_reading_is_finished(self):
        sid = self.sent_by_ravi()
        self.assertEqual(self.mine()['sent'][0]['extraction'], None)  # not looked at yet
        self.extract(NoRuleModel())
        self.assertEqual(self.updates()[-1], ('nothing_found', sid, None, None))
        item = self.mine()['sent'][0]
        self.assertEqual((item['extraction'], item['found_waiting'], item['changes'], item['new']), ('done', 0, [], True))
        from ruleledger.persistence.delivery import deliver_proposal_updates, set_contact
        try:
            from test_delivery import Recorder
        except ImportError:  # pragma: no cover
            from tests.test_delivery import Recorder
        set_contact(self.db, organization_id='a', workspace_id='ap', identity=self.owner, principal_id='ravi', channel='email', address='ravi@example.com')
        email = Recorder('email')
        deliver_proposal_updates(self.db, 'a', senders={'email': email}, app_url='https://rl.example.com')
        (address, content), = [s for s in email.sent if 'No rule found' in s[1]['subject']]
        self.assertEqual(content['subject'], 'No rule found in the message you sent')
        self.assertIn('found no rule or rule change in it', content['text'])
        self.assertNotIn('see you Monday', json.dumps(email.sent))  # what they sent never leaves

    def test_no_update_when_something_was_found(self):
        self.sent_by_ravi()
        self.extract(OneRuleModel())
        self.assertNotIn('nothing_found', [u[0] for u in self.updates()])
        self.assertEqual(self.mine()['sent'][0]['found_waiting'], 1)

    def test_no_update_when_a_later_run_repeats_what_is_already_waiting(self):
        """A new model reads the message again: the rule it finds is already with the owner, so the new run stores nothing."""
        from ruleledger.ai.governance import Route
        from ruleledger.persistence.extraction_jobs import configure, discover, process_one
        self.sent_by_ravi()
        self.extract(OneRuleModel())
        newer = OneRuleModel()
        newer.model_id = 'newer-model'
        configure(self.db, organization_id='a', workspace_id='ap', identity=self.owner, model_id=newer.model_id, enabled=True)
        discover(self.db, 'a')
        while process_one(self.db, 'a', route=Route(newer.model_id, 1000, 1000, 1, 1), model=newer):
            pass
        self.assertEqual(self.db.execute("SELECT count(*) FROM extraction_jobs WHERE status='ready'").fetchone()[0], 2)
        self.assertEqual(self.db.execute('SELECT count(*) FROM extraction_proposals').fetchone()[0], 1)
        self.assertNotIn('nothing_found', [u[0] for u in self.updates()])


if __name__ == '__main__':
    unittest.main()
