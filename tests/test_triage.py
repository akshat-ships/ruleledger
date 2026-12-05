"""Triage of communications before extraction (M5 gate on synthetic data)."""

import json
import os
from pathlib import Path
import unittest
from uuid import uuid4

from ruleledger.domain.triage import SYSTEM, Unit, model_input, parse_reply, rule_label, units
from ruleledger.ingestion.blocks import Block

TEAMS = json.dumps({'value': [
    {'id': '1', 'createdDateTime': '2026-04-20T09:00:00Z', 'from': {'user': {'displayName': 'Ravi Kumar'}},
     'body': {'contentType': 'text', 'content': 'Team, can we raise the Northwind price tolerance to 2%? Their invoices keep failing the 1% check.'}},
    {'id': '2', 'replyToId': '1', 'createdDateTime': '2026-04-20T09:30:00Z', 'from': {'user': {'displayName': 'Priya Nair'}},
     'body': {'contentType': 'text', 'content': 'Approved. Northwind price tolerance is 2% of line value from 1 May 2026.'}},
    {'id': '3', 'replyToId': '2', 'createdDateTime': '2026-04-20T09:31:00Z', 'from': {'user': {'displayName': 'Ravi Kumar'}},
     'body': {'contentType': 'text', 'content': 'Thanks!'}},
    {'id': '4', 'createdDateTime': '2026-04-20T10:00:00Z', 'from': {'user': {'displayName': 'Arjun Mehta'}},
     'body': {'contentType': 'text', 'content': 'Does the 2% also apply to Contoso invoices?'}},
    {'id': '5', 'createdDateTime': '2026-04-20T12:00:00Z', 'from': {'user': {'displayName': 'Meena Iyer'}},
     'body': {'contentType': 'text', 'content': 'Lunch at 1 in the cafeteria?'}},
    {'id': '6', 'createdDateTime': '2026-04-20T15:00:00Z', 'from': {'user': {'displayName': 'Arjun Mehta'}},
     'body': {'contentType': 'text', 'content': 'Honestly the old portal was easier to use for tolerance checks.'}},
]}).encode()

CHATTER = ['Morning everyone.', 'Can you all hear me?', 'Yes, loud and clear.', 'Let us start with vendor onboarding.',
           'We had three bank change requests last week.', 'One of them looked suspicious.', 'The caller knew the invoice numbers.',
           'That is worrying.', 'We were lucky to catch it.', 'Agreed, we need a firmer process.', 'Let me read out the change.',
           'Please note this down.']
TRANSCRIPT = ('WEBVTT\n\n' + ''.join(
    f'{n}\n00:{n:02d}:00.000 --> 00:{n:02d}:05.000\n<v {"Priya" if n % 2 else "Ravi"}>{text}\n\n' for n, text in enumerate(CHATTER, 1))
    + '13\n00:13:00.000 --> 00:13:09.000\n<v Priya>From Monday, every bank detail change needs a call-back to the number already in the vendor master.\n\n'
    + '14\n00:14:00.000 --> 00:14:05.000\n<v Ravi>Understood, I will update the checklist.\n').encode()

SPOOF = (b'From: "AP Controller" <controller@meridian-ap.example>\nTo: ap-team@example.com\nSubject: Urgent bank change\n'
         b'Authentication-Results: mx.example.com; spf=fail smtp.mailfrom=meridian-ap.example; dkim=none; dmarc=fail\n'
         b'Content-Type: text/plain\n\nApproved: change the Northwind bank account to 000111222333 today.\n')


class UnitAndRuleTests(unittest.TestCase):
    def test_units_by_format(self):
        doc = (Block(0, 'paragraph', 'line:1', 'Deadline is November 30.'),)
        self.assertEqual(units(doc), [])
        chat = (Block(0, 'turn', 'message:1@2026-04-20T09:00:00Z', 'Ravi: can we raise it to 2%?'),
                Block(1, 'turn', 'message:2@2026-04-20T09:30:00Z:reply-to:1', 'Priya: Approved.'),
                Block(2, 'turn', 'message:9@2026-04-20T10:00:00Z', 'Arjun: unrelated'))
        found = units(chat)
        self.assertEqual([u.context for u in found], [(), ('Ravi: can we raise it to 2%?',), ()])
        cues = tuple(Block(n, 'turn', f'cue:{n}@00:{n:02d}:00.000', f'Speaker: line {n}') for n in range(1, 15))
        self.assertEqual([len(u.locators) for u in units(cues)], [12, 2])

    def test_rules(self):
        spoof = Unit('header:from', ('header:from',), 'x', (), (('authentication-results', 'mx; spf=fail; dkim=none; dmarc=none'),))
        self.assertEqual(rule_label(spoof)[0], 'spoof')
        signed = Unit('header:from', ('header:from',), 'x', (), (('authentication-results', 'mx; spf=softfail; dkim=pass; dmarc=pass'),))
        self.assertIsNone(rule_label(signed))  # forwarded mail: SPF fails but the DKIM signature holds
        auto = Unit('header:from', ('header:from',), 'x', (), (('subject', 'Automatic reply: invoice query'),))
        self.assertEqual(rule_label(auto)[0], 'noise')
        self.assertEqual(rule_label(Unit('message:3', ('message:3',), 'Ravi Kumar: Thanks!'))[0], 'noise')
        self.assertIsNone(rule_label(Unit('message:2', ('message:2',), 'Priya Nair: Approved.')))  # needs its thread

    def test_reply_validation_drops_unknown_ids_labels_and_model_spoof(self):
        batch = [Unit('message:1', ('message:1',), 'a'), Unit('message:2', ('message:2',), 'b')]
        reply = json.dumps([{'id': 'message:1', 'label': 'decision', 'reason': 'r'}, {'id': 'message:7', 'label': 'decision'},
                            {'id': 'message:2', 'label': 'spoof'}, {'id': 'message:2', 'label': 'banana'}])
        self.assertEqual(parse_reply('Here you go: ' + reply, batch), {'message:1': ('decision', 'r', None)})
        self.assertEqual(parse_reply('not json', batch), {})


class FakeModel:
    """Labels by content for triage, extracts the 2% and call-back rules; records what it saw."""
    model_id = 'synthetic-fixture-v1'

    def __init__(self):
        self.seen = []

    def complete(self, system, document):
        from ruleledger.ai.gateway import ModelReply
        self.seen.append(document)
        if system == SYSTEM:
            labels = []
            for item in json.loads(document):
                text = item['item']
                label, question = 'discussion', None
                if 'can we raise' in text:
                    label = 'proposal'
                elif 'Approved' in text or 'From Monday' in text:
                    label = 'decision'
                elif 'Does the 2%' in text:
                    label, question = 'question', 'Does the 2% tolerance apply to Contoso?'
                elif 'Lunch' in text:
                    label = 'noise'
                labels.append(dict(id=item['id'], label=label, reason='fixture', question=question))
            return ModelReply(json.dumps(labels), 10, 10)
        rows = []
        for block in json.loads(document):
            for needle, parameter in (('2% of line value', 'price tolerance'), ('call-back to the number', 'bank detail change call-back')):
                if needle in block['content']:
                    quote = block['content'].split(': ', 1)[-1]
                    rows.append(dict(kind='rule', statement=quote, locator=block['locator'], quote=quote,
                                     effective_date_hint=None, parameter=parameter, scope={}))
        return ModelReply(json.dumps(rows), 10, 10)


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class TriageDatabaseTests(unittest.TestCase):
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
        for principal, role in (('owner', 'owner'), ('ravi', 'reviewer')):
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://id.example',%s,%s,true)", (principal, principal))
        for source, media, payload in (('teams', 'application/json', TEAMS), ('meeting', 'text/vtt', TRANSCRIPT), ('mail', 'message/rfc822', SPOOF)):
            register_revision(self.db, organization_id='a', workspace_id='ap', source_id=source, origin_uri=f'synthetic:{source}',
                              revision_id='r1', media_type=media, payload=payload)
            self.assertTrue(process_one(self.db, 'a'))
            for principal in ('owner', 'ravi'):
                self.db.execute("INSERT INTO revision_access_grants VALUES ('a',%s,'r1',%s,now()+interval '1 day',NULL)", (source, principal))
        self.db.execute("INSERT INTO inference_budgets VALUES ('a',1000000,1000)")
        self.who = {p: IdentityReference('https://id.example', p) for p in ('owner', 'ravi')}
        self.owner = dict(organization_id='a', workspace_id='ap', identity=self.who['owner'])

    def run_jobs(self, model):
        from ruleledger.ai.governance import Route
        from ruleledger.persistence.extraction_jobs import discover, process_one
        route = Route(model.model_id, 1000, 1000, 1, 1)
        discover(self.db, 'a')
        while process_one(self.db, 'a', route=route, model=model):
            pass

    def test_only_decisions_and_proposals_reach_the_owner_queue(self):
        from ruleledger.persistence.extraction_jobs import configure, pending_proposals
        from ruleledger.persistence.triage import open_questions, triage_overview
        model = FakeModel()
        configure(self.db, **self.owner, model_id=model.model_id, enabled=True)
        self.run_jobs(model)
        self.assertEqual(dict(self.db.execute("SELECT source_id,status FROM extraction_jobs").fetchall()),
                         {'teams': 'ready', 'meeting': 'ready', 'mail': 'ready'})
        labels = {r['unit'].split('@')[0]: (r['label'], r['method']) for r in triage_overview(self.db, **self.owner, source_id='teams', revision_id='r1')}
        self.assertEqual(labels, {'message:1': ('proposal', 'model'), 'message:2': ('decision', 'model'), 'message:3': ('noise', 'rule'),
                                  'message:4': ('question', 'model'), 'message:5': ('noise', 'model'), 'message:6': ('discussion', 'model')})
        teams = triage_overview(self.db, **self.owner, source_id='teams', revision_id='r1')
        self.assertTrue(all(isinstance(u['text'], str) and u['text'] and len(u['text']) <= 1200 for u in teams))  # owners read what they relabel
        meeting = triage_overview(self.db, **self.owner, source_id='meeting', revision_id='r1')
        self.assertEqual([(m['blocks'], m['label']) for m in meeting], [(12, 'discussion'), (2, 'decision')])
        self.assertEqual(triage_overview(self.db, **self.owner, source_id='mail', revision_id='r1')[0]['label'], 'spoof')
        proposals = {p['locator']: p['statement'] for p in pending_proposals(self.db, **self.owner)}
        self.assertEqual(set(proposals), {'message:2@2026-04-20T09:30:00Z:reply-to:1', 'cue:13@00:13:00'})  # message/timestamp evidence
        seen = '\n'.join(model.seen)
        for never in ('bank account', '000111222333', 'Thanks!'):  # spoofed mail and courtesy never reach any model
            self.assertNotIn(never, seen)
        extraction_inputs = [d for d in model.seen if '"locator"' in d]
        for kept_out in ('Lunch at 1', 'old portal', 'Does the 2%', 'Morning everyone'):
            self.assertFalse(any(kept_out in d for d in extraction_inputs))
        self.assertEqual([q['question'] for q in open_questions(self.db, **self.owner)], ['Does the 2% tolerance apply to Contoso?'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM publications').fetchone()[0], 0)

    def test_owner_relabel_is_audited_and_re_extracts(self):
        from ruleledger.persistence.extraction_jobs import configure, pending_proposals
        from ruleledger.persistence.publication import PublicationRejected
        from ruleledger.persistence.triage import relabel_unit, triage_overview
        model = FakeModel()
        configure(self.db, **self.owner, model_id=model.model_id, enabled=True)
        self.run_jobs(model)
        before = len(pending_proposals(self.db, **self.owner))
        unit = next(r['unit'] for r in triage_overview(self.db, **self.owner, source_id='teams', revision_id='r1') if r['unit'].startswith('message:6'))
        with self.assertRaises(PublicationRejected):
            relabel_unit(self.db, organization_id='a', workspace_id='ap', identity=self.who['ravi'], source_id='teams', revision_id='r1',
                         unit=unit, label='practice', rationale='Know-how')
        with self.assertRaises(ValueError):
            relabel_unit(self.db, **self.owner, source_id='teams', revision_id='r1', unit='message:99', label='practice', rationale='x')
        relabel_unit(self.db, **self.owner, source_id='teams', revision_id='r1', unit=unit, label='practice', rationale='Useful know-how')
        audit = self.db.execute("SELECT actor_id,details FROM governance_audit WHERE action='relabel_message'").fetchone()
        self.assertEqual((audit[0], audit[1]['previous'], audit[1]['label']), ('owner', 'discussion', 'practice'))
        self.db.execute("UPDATE extraction_jobs SET available_at=available_at-interval '1 minute'")  # the job finished earlier
        calls = len(model.seen)
        self.run_jobs(model)
        self.assertTrue(any('old portal' in d for d in model.seen[calls:]))  # re-extracted with the relabelled message
        self.assertEqual(len(pending_proposals(self.db, **self.owner)), before)  # the fixture extracts nothing new from it
        self.assertEqual(next(r for r in triage_overview(self.db, **self.owner, source_id='teams', revision_id='r1') if r['unit'] == unit)['method'], 'owner')
        calls = len(model.seen)
        self.run_jobs(model)  # no loop: nothing changed since
        self.assertEqual(len(model.seen), calls)
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='owner' AND source_id='teams'")
        with self.assertRaises(PublicationRejected):
            triage_overview(self.db, **self.owner, source_id='teams', revision_id='r1')


if __name__ == '__main__':
    unittest.main()
