"""Expert capture, the escalation reply loop, and document edit drafts (M6c)."""

import json
import os
import unittest

from ruleledger.persistence.authorization import IdentityReference
from uuid import uuid4

from ruleledger.persistence.document_edits import check, diff

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture


class CheckTests(unittest.TestCase):
    def test_checks_and_diff(self):
        original = '5.2 Excess over the PO price is allowed up to 1% of line value, capped at Rs 500 per line.'
        good = original.replace('1%', '2%')
        new, old = 'Price tolerance is 2% of line value from 1 May 2026.', 'Price tolerance is 1% of line value.'
        self.assertEqual(check(original, good, new, old), [])
        problems = check(original, original, new, old)
        self.assertEqual(len(problems), 3)  # unchanged, new figure missing, old figure kept
        self.assertIn("missing: 2%", problems[1])
        self.assertIn('Redacted', check(original, good + ' Call [PHONE].', new, old)[0])
        self.assertEqual(diff(original, good)[1:3], [('delete', '1%'), ('insert', '2%')])


class FakeModel:
    model_id = 'fixture-edit-v1'

    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def complete(self, system, document):
        from ruleledger.ai.gateway import ModelReply
        self.prompts.append(json.loads(document))
        return ModelReply(self.reply(json.loads(document)), 10, 10)


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class CaptureDatabaseTests(ChangeFixture, unittest.TestCase):
    def escalated(self):
        from ruleledger.persistence.human_review import escalate_question
        job = str(uuid4())
        self.db.execute("""INSERT INTO answer_jobs (organization_id,workspace_id,id,principal_id,issuer,subject,request_key,question,valid_at,known_at,context,status)
            VALUES ('a','ap',%s,'ravi','https://id.example','ravi',%s,'Does the 2%% tolerance apply to Contoso invoices?',now(),now(),'{}','needs_review')""", (job, job))
        escalate_question(self.db, **self.scope, identity=self.who['ravi'], job_id=job, reviewer_id='priya', consent=True)
        return job

    def test_expert_reply_is_input_that_owners_take_in_through_quarantine(self):
        from ruleledger.domain.triage import units
        from ruleledger.ingestion.intake import process_one
        from ruleledger.ingestion.screening import ScreeningResult, screen_upload
        from ruleledger.persistence.capture import decide_submission, list_submissions, my_escalations, reply_to_question
        from ruleledger.persistence.publication import PublicationRejected
        from ruleledger.persistence.quarantine_release import release_upload
        from ruleledger.persistence.quarantine_review import assign_upload_review, decide_upload_review
        job = self.escalated()
        with self.assertRaises(PublicationRejected):  # only the assigned expert may answer
            reply_to_question(self.db, **self.scope, identity=self.who['owner'], job_id=job, reply='Yes.')
        submission = reply_to_question(self.db, **self.scope, identity=self.who['priya'], job_id=job,
                                       reply='Yes. Contoso follows the same 2% tolerance; there is no client exception.')
        with self.assertRaises(PublicationRejected):
            reply_to_question(self.db, **self.scope, identity=self.who['priya'], job_id=job, reply='Again')
        self.assertEqual(self.db.execute('SELECT status FROM question_reviews WHERE job_id=%s', (job,)).fetchone()[0], 'resolved')
        self.assertEqual(my_escalations(self.db, **self.scope, identity=self.who['ravi'])[0]['reply'], 'waiting for owner')
        self.assertEqual(self.db.execute('SELECT count(*) FROM publications').fetchone()[0], 0)  # nothing became knowledge
        with self.assertRaises(PublicationRejected):
            list_submissions(self.db, **self.scope, identity=self.who['priya'])
        pending = list_submissions(self.db, **self.scope, identity=self.who['owner'])
        self.assertEqual(pending[0]['messages'][0], 'Does the 2% tolerance apply to Contoso invoices?')
        decision = dict(**self.scope, identity=self.who['owner'], submission_id=submission, accept=True, rationale='Expert answer worth reviewing')
        accepted = decide_submission(self.db, **decision)
        self.assertEqual(decide_submission(self.db, **decision), accepted)  # idempotent
        with self.assertRaises(PublicationRejected):
            decide_submission(self.db, **dict(decision, accept=False))
        self.assertEqual(my_escalations(self.db, **self.scope, identity=self.who['ravi'])[0]['reply'], 'being reviewed into the knowledge base')
        self.assertEqual(self.db.execute("SELECT count(*) FROM governance_audit WHERE action='accept_submission'").fetchone()[0], 1)
        # The ordinary upload path: screening, second-person review, release, parsing.
        upload = dict(**self.scope, upload_id=accepted['upload_id'])
        receipt = screen_upload(self.db, **upload, scanner_id='clamav-local', scanner=lambda _: ScreeningResult('clean', 'fixture-v1'))['receipt_id']
        assign_upload_review(self.db, **upload, identity=self.who['owner'], reviewer_id='priya', authorized=True)
        decide_upload_review(self.db, **upload, identity=self.who['priya'], receipt_id=receipt, approved=True, rationale='Internal expert answer', reviewed_original=True)
        released = release_upload(self.db, **upload, identity=self.who['owner'], receipt_id=receipt, authorized=True, reviewer_access=True)
        self.assertTrue(process_one(self.db, 'a'))
        blocks = self.db.execute('SELECT ordinal,kind,locator,content FROM canonical_blocks WHERE source_id=%s ORDER BY ordinal',
                                 (released['source_id'],)).fetchall()
        from ruleledger.ingestion.blocks import Block
        found = units(tuple(Block(*b) for b in blocks))
        self.assertEqual(found[1].context, ('Question: Does the 2% tolerance apply to Contoso invoices?',))  # triage sees the question

    def test_know_how_interview(self):
        from ruleledger.persistence.capture import capture_know_how, decide_submission, list_submissions, questions
        from ruleledger.persistence.publication import PublicationRejected
        self.assertEqual([q['key'] for q in questions()], ['subject', 'habit', 'trigger', 'what_to_do', 'evidence'])
        answers = dict(subject='Northwind Infrastructure', habit='They send revised invoices without marking them as revised.',
                       what_to_do='Compare the invoice number with last month before posting.')
        sid = capture_know_how(self.db, **self.scope, identity=self.who['ravi'], answers=answers)
        for bad in (dict(answers, habit=''), dict(answers, colour='blue'), dict(answers, subject='x' * 201)):
            with self.assertRaises(PublicationRejected):
                capture_know_how(self.db, **self.scope, identity=self.who['ravi'], answers=bad)
        item = list_submissions(self.db, **self.scope, identity=self.who['owner'])[0]
        self.assertEqual((item['title'], item['author_id']), ('Know-how: Northwind Infrastructure', 'ravi'))
        self.assertIn('What to do: Compare the invoice number', item['messages'][0])
        self.assertNotIn('How you know', item['messages'][0])  # optional answers left out
        self.assertEqual(decide_submission(self.db, **self.scope, identity=self.who['owner'], submission_id=sid, accept=False,
                                           rationale='Already covered')['status'], 'rejected')
        self.assertEqual(self.db.execute("SELECT count(*) FROM quarantined_uploads").fetchone()[0], 0)

    def test_a_message_sent_from_teams_waits_for_the_owner(self):
        from ruleledger.persistence.capture import decide_submission, forward_message, list_submissions
        from ruleledger.persistence.publication import PublicationRejected
        args = dict(request_key='teams:act-9', author_name='Rohan Mehta', sent_at='2026-12-16T10:15:00Z',
                    text='Northwind: tolerance 3% from Monday', note='Price tolerance for Northwind')
        sid = forward_message(self.db, **self.scope, identity=self.who['ravi'], **args)
        self.assertEqual(forward_message(self.db, **self.scope, identity=self.who['ravi'], **args), sid)  # a resent action: same submission
        self.assertEqual(self.db.execute("SELECT count(*) FROM knowledge_submissions WHERE kind='forwarded_message'").fetchone()[0], 1)
        (item,) = [i for i in list_submissions(self.db, **self.scope, identity=self.who['owner']) if i['submission_id'] == sid]
        self.assertEqual((item['kind'], item['author_id'], item['title']), ('forwarded_message', 'ravi', 'From Teams: Northwind: tolerance 3% from Monday'))
        self.assertEqual(item['messages'], ['Northwind: tolerance 3% from Monday', 'Price tolerance for Northwind'])
        payload = self.db.execute('SELECT payload FROM knowledge_submissions WHERE id=%s', (sid,)).fetchone()[0]
        self.assertEqual((payload['value'][0]['from']['user']['displayName'], payload['value'][1]['replyToId']), ('Rohan Mehta', '1'))
        without_note = forward_message(self.db, **self.scope, identity=self.who['ravi'], **dict(args, request_key='teams:act-10', note=''))
        self.assertEqual(len(self.db.execute('SELECT payload FROM knowledge_submissions WHERE id=%s', (without_note,)).fetchone()[0]['value']), 1)
        with self.assertRaises(PublicationRejected):
            forward_message(self.db, **self.scope, identity=IdentityReference('https://id.example', 'stranger'), **dict(args, request_key='teams:x'))
        with self.assertRaises(PublicationRejected):
            forward_message(self.db, **self.scope, identity=self.who['ravi'], **dict(args, request_key='teams:y', text=''))
        self.assertEqual(decide_submission(self.db, **self.scope, identity=self.who['owner'], submission_id=sid, accept=False,
                                           rationale='Not a rule')['status'], 'rejected')

    def source(self, source_id, text):
        from ruleledger.ingestion.intake import process_one, register_revision
        register_revision(self.db, organization_id='a', workspace_id='ap', source_id=source_id, origin_uri=source_id, revision_id='v1',
                          media_type='text/plain', payload=text.encode())
        self.assertTrue(process_one(self.db, 'a'))
        for principal in self.people:
            self.db.execute("INSERT INTO revision_access_grants VALUES ('a',%s,'v1',%s,now()+interval '1 day',NULL)", (source_id, principal))

    def publish_from(self, statement, source_id, locator, valid_from, replaces=None):
        from ruleledger.persistence.human_review import assign_candidate, decide_candidate, preview_candidate
        cid = str(uuid4())
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,submitted_at,replaces_version_id)
            VALUES ('a','ap',%s,%s,%s,%s,'owner',now(),%s)""", (cid, self.claim, statement, valid_from, replaces))
        self.db.execute("INSERT INTO candidate_evidence VALUES ('a','ap',%s,%s,'v1',%s)", (cid, source_id, locator))
        assign_candidate(self.db, **self.scope, identity=self.who['owner'], candidate_id=cid, reviewer_id='priya', rationale='route')
        preview = preview_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=cid)
        decide_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=cid, decision_digest=preview['decision_digest'], approve=True, rationale='ok')
        return self.db.execute('SELECT p.id,v.id FROM publications p JOIN claim_versions v ON v.publication_id=p.id WHERE p.candidate_id=%s', (cid,)).fetchone()

    def test_edit_drafts_for_documents_still_stating_the_old_rule(self):
        from ruleledger.ai.governance import Route
        from ruleledger.persistence.document_edits import decide_edit_draft, draft_edits, list_edit_drafts
        from ruleledger.persistence.publication import PublicationRejected
        self.db.execute("INSERT INTO inference_budgets VALUES ('a',1000000,1000)")
        self.source('manual:sop', 'AP SOP v4\n\n5.2 Excess over the PO price is allowed up to 1% of line value, capped at Rs 500 per line.\n')
        self.source('manual:memo', 'Memo from the AP Controller\n\nFrom 1 May 2026 the price tolerance is 2% of line value.\n')
        sop_line = self.db.execute("SELECT locator FROM canonical_blocks WHERE source_id='manual:sop' AND content LIKE '5.2%'").fetchone()[0]
        memo_line = self.db.execute("SELECT locator FROM canonical_blocks WHERE source_id='manual:memo' AND content LIKE 'From%'").fetchone()[0]
        _, v1 = self.publish_from('Price tolerance is 1% of line value.', 'manual:sop', sop_line, '2026-01-01')
        change, _ = self.publish_from('Price tolerance is 2% of line value from 1 May 2026.', 'manual:memo', memo_line, '2026-05-01', replaces=v1)
        model = FakeModel(lambda d: json.dumps({'revised_text': d['passage'].replace('1%', '2%'), 'summary': 'Tolerance raised to 2%.'}))
        route = Route(model.model_id, 2000, 500, 1, 1)
        self.assertEqual(draft_edits(self.db, 'a', route=route, model=model), 2)  # both publications scanned
        self.assertEqual(len(model.prompts), 1)  # only the change has a still-current document to fix
        self.assertEqual(draft_edits(self.db, 'a', route=route, model=model), 0)
        drafts = list_edit_drafts(self.db, **self.scope, identity=self.who['owner'])
        self.assertEqual(len(drafts), 1)
        draft = drafts[0]
        self.assertEqual((draft['change_id'], draft['source_id'], draft['problems']), (change, 'manual:sop', []))
        self.assertIn(('insert', '2%'), [tuple(d) for d in draft['diff']])
        self.assertIn('source_title', draft)
        with self.assertRaises(PublicationRejected):
            list_edit_drafts(self.db, **self.scope, identity=self.who['priya'])
        key = dict(change_id=change, source_id='manual:sop', revision_id='v1', locator=sop_line)
        decide_edit_draft(self.db, **self.scope, identity=self.who['owner'], **key, applied=True, rationale='SOP v4.1 issued')
        with self.assertRaises(PublicationRejected):
            decide_edit_draft(self.db, **self.scope, identity=self.who['owner'], **key, applied=False, rationale='again')
        self.assertEqual(list_edit_drafts(self.db, **self.scope, identity=self.who['owner'], status='applied')[0]['locator'], sop_line)
        self.assertEqual(self.db.execute("SELECT count(*) FROM governance_audit WHERE action='apply_edit_draft'").fetchone()[0], 1)

    def test_no_draft_when_the_document_was_itself_updated_or_superseded(self):
        from ruleledger.ai.governance import Route
        from ruleledger.persistence.document_edits import draft_edits
        self.db.execute("INSERT INTO inference_budgets VALUES ('a',1000000,1000)")
        self.source('manual:sop', 'AP SOP\n\n5.2 Tolerance is 1% of line value.\n\n5.2 (rev) Tolerance is 2% of line value.\n')
        lines = [r[0] for r in self.db.execute("SELECT locator FROM canonical_blocks WHERE source_id='manual:sop' AND content LIKE '5.2%' ORDER BY ordinal")]
        _, v1 = self.publish_from('Tolerance is 1% of line value.', 'manual:sop', lines[0], '2026-01-01')
        self.publish_from('Tolerance is 2% of line value.', 'manual:sop', lines[1], '2026-05-01', replaces=v1)  # same document
        model = FakeModel(lambda d: self.fail('no model call expected'))
        draft_edits(self.db, 'a', route=Route(model.model_id, 2000, 500, 1, 1), model=model)
        self.assertEqual(self.db.execute('SELECT count(*) FROM document_edit_drafts').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
