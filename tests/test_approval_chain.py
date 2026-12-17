import unittest
from datetime import datetime, timedelta, timezone

from ruleledger.domain.approval_chain import ChainInvalid, Step, Vote, acting_for, can_vote, evaluate, validate

T0 = datetime(2026, 12, 7, 4, 0, tzinfo=timezone.utc)
CHAIN = validate([
    Step(1, 'Team lead', frozenset({'lead'})),
    Step(2, 'Process manager', frozenset({'manager'})),
    Step(2, 'Client', frozenset({'client-a', 'client-b', 'client-c'}), required=2, external=True),
])


def at(hours):
    return T0 + timedelta(hours=hours)


class ChainRuleTests(unittest.TestCase):
    def test_order_parallel_steps_and_quorum(self):
        state = evaluate(CHAIN, (), T0)
        self.assertEqual([(s.step.name, s.status) for s in state.steps],
                         [('Team lead', 'active'), ('Client', 'waiting'), ('Process manager', 'waiting')])
        votes = (Vote('Team lead', 'lead', True, at(1)),)
        state = evaluate(CHAIN, votes, T0)
        self.assertEqual({s.step.name: (s.status, s.active_since) for s in state.active},
                         {'Client': ('active', at(1)), 'Process manager': ('active', at(1))})  # in parallel, from the lead's approval
        votes += (Vote('Process manager', 'manager', True, at(2)), Vote('Client', 'client-a', True, at(3)))
        self.assertEqual(evaluate(CHAIN, votes, T0).status, 'in_progress')  # the client needs 2 of 3
        votes += (Vote('Client', 'client-c', True, at(5)),)
        self.assertEqual(evaluate(CHAIN, votes, T0).status, 'approved')

    def test_one_rejection_rejects(self):
        votes = (Vote('Team lead', 'lead', True, at(1)), Vote('Client', 'client-b', False, at(2)))
        state = evaluate(CHAIN, votes, T0)
        self.assertEqual(state.status, 'rejected')
        self.assertEqual(can_vote(state, 'Process manager', 'manager', 'owner', frozenset({'lead', 'client-b'})), 'The approval chain is closed')

    def test_who_may_vote(self):
        state = evaluate(CHAIN, (), T0)
        self.assertIsNone(can_vote(state, 'Team lead', 'lead', 'owner', frozenset()))
        self.assertEqual(can_vote(state, 'Team lead', 'lead', 'lead', frozenset()), 'The person who submitted a change cannot approve it')
        self.assertEqual(can_vote(state, 'Client', 'client-a', 'owner', frozenset()), 'This step is not waiting for a decision')
        self.assertEqual(can_vote(state, 'Team lead', 'manager', 'owner', frozenset()), 'You are not an approver for this step')
        both = validate([Step(1, 'Lead', frozenset({'priya'})), Step(2, 'Manager', frozenset({'priya', 'ravi'}))])
        state = evaluate(both, (Vote('Lead', 'priya', True, at(1)),), T0)
        self.assertEqual(can_vote(state, 'Manager', 'priya', 'owner', frozenset({'priya'})), 'You have already voted on this change')
        self.assertIsNone(can_vote(state, 'Manager', 'ravi', 'owner', frozenset({'priya'})))

    def test_delegation(self):
        state = evaluate(CHAIN, (), T0, {('Team lead', 'lead'): 'deputy'})
        self.assertEqual(can_vote(state, 'Team lead', 'lead', 'owner', frozenset()), 'You are not an approver for this step')
        self.assertIsNone(can_vote(state, 'Team lead', 'deputy', 'owner', frozenset()))
        self.assertEqual(acting_for(state, 'Team lead', 'deputy'), 'lead')
        state = evaluate(CHAIN, (Vote('Team lead', 'deputy', True, at(1), on_behalf_of='lead'),), T0, {('Team lead', 'lead'): 'deputy'})
        self.assertEqual([s.step.name for s in state.active], ['Client', 'Process manager'])

    def test_validation(self):
        for bad in ([], [Step(1, 'A', frozenset({'x'})), Step(3, 'B', frozenset({'y'}))],
                    [Step(1, 'A', frozenset({'x'})), Step(2, 'a', frozenset({'y'}))],
                    [Step(1, 'A', frozenset({'x'}), required=2)], [Step(1, 'A', frozenset())],
                    [Step(1, 'A', frozenset({'x'}), deadline_days=0)], [Step(1, '<script>', frozenset({'x'}))],
                    [Step(i, f'S{i}', frozenset({'x'})) for i in range(1, 10)]):
            with self.subTest(bad=bad), self.assertRaises(ChainInvalid):
                validate(bad)


if __name__ == '__main__':
    unittest.main()


import json
import os
from pathlib import Path
from uuid import uuid4

CHAT = json.dumps({'value': [
    {'id': '31', 'createdDateTime': '2026-12-04T09:30:00Z', 'from': {'user': {'displayName': 'Northwind AP Head'}},
     'body': {'contentType': 'text', 'content': 'From Monday, Northwind price tolerance is 3% of line value.'}}]}).encode()
PEOPLE = {'owner': 'owner', 'lead': 'reviewer', 'manager': 'reviewer', 'client1': 'reviewer', 'client2': 'reviewer',
          'deputy': 'reviewer', 'ravi': 'reviewer'}


class OneRuleModel:
    model_id = 'synthetic-chain-v1'

    def complete(self, system, document):
        from ruleledger.ai.gateway import ModelReply
        from ruleledger.domain.triage import SYSTEM
        if system == SYSTEM:
            return ModelReply(json.dumps([dict(id=i['id'], label='decision', reason='fixture') for i in json.loads(document)]), 1, 1)
        block = json.loads(document)[0]
        quote = block['content'].split(': ', 1)[-1]
        return ModelReply(json.dumps([dict(kind='proposed_change', statement=quote, locator=block['locator'], quote=quote,
                                           effective_date_hint=None, parameter='price tolerance', scope={'client': 'Northwind'},
                                           effective_phrase='From Monday')]), 1, 1)


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class ApprovalChainDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.ai.governance import Route
        from ruleledger.ingestion.intake import process_one, register_revision
        from ruleledger.ingestion.proposals import stage_candidate
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.catalog import register_catalog_claim
        from ruleledger.persistence.extraction_jobs import configure, discover, pending_proposals, process_one as extract_one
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
        self.who = {p: IdentityReference('https://id.example', p) for p in PEOPLE}
        register_revision(self.db, organization_id='a', workspace_id='ap', source_id='chat', origin_uri='synthetic:chat',
                          revision_id='r1', media_type='application/json', payload=CHAT)
        self.assertTrue(process_one(self.db, 'a'))
        for principal in PEOPLE:
            self.db.execute("INSERT INTO revision_access_grants VALUES ('a','chat','r1',%s,now()+interval '1 day',NULL)", (principal,))
        self.db.execute("INSERT INTO inference_budgets VALUES ('a',1000000,1000)")
        model = OneRuleModel()
        configure(self.db, **self.as_('owner'), model_id=model.model_id, enabled=True)
        discover(self.db, 'a')
        while extract_one(self.db, 'a', route=Route(model.model_id, 1000, 1000, 1, 1), model=model):
            pass
        proposal = pending_proposals(self.db, **self.as_('owner'))[0]
        self.claim = register_catalog_claim(self.db, organization_id='a', workspace_id='ap', owner_id='owner', topic='Price tolerance',
                                            label='Northwind tolerance', applicability={'client': 'Northwind'})
        from datetime import datetime, timezone
        self.candidate = stage_candidate(self.db, organization_id='a', workspace_id='ap', proposal_id=proposal['proposal_id'],
                                         owner_id='owner', claim_id=self.claim, confirmed_statement='Northwind price tolerance is 3%.',
                                         valid_from=datetime(2026, 12, 6, 18, 30, tzinfo=timezone.utc))

    def as_(self, who):
        return dict(organization_id='a', workspace_id='ap', identity=self.who[who])

    def define(self, **overrides):
        from ruleledger.persistence.approval_chains import define_chain
        steps = [dict(position=1, name='Team lead', members=['lead'], deadline_days=1, escalate_to='manager'),
                 dict(position=2, name='Process manager', members=['manager']),
                 dict(position=2, name='Client', members=['client1', 'client2'], required=1, deadline_days=2, external=True)]
        return define_chain(self.db, **self.as_('owner'), risk='normal', name='Northwind standard', steps=overrides.get('steps', steps))

    def assign(self):
        from ruleledger.persistence.human_review import assign_candidate
        assign_candidate(self.db, **self.as_('owner'), candidate_id=self.candidate, reviewer_id='ravi', rationale='Final check')

    def vote(self, who, approve=True):
        from ruleledger.persistence.approval_chains import preview_approval, vote
        preview = preview_approval(self.db, **self.as_(who), candidate_id=self.candidate)
        return vote(self.db, **self.as_(who), candidate_id=self.candidate, step=preview['step'], decision_digest=preview['decision_digest'],
                    approve=approve, rationale=f'{who} checked the quote')

    def final(self, approve=True):
        from ruleledger.persistence.human_review import decide_candidate, preview_candidate
        preview = preview_candidate(self.db, **self.as_('ravi'), candidate_id=self.candidate)
        return decide_candidate(self.db, **self.as_('ravi'), candidate_id=self.candidate, decision_digest=preview['decision_digest'],
                                approve=approve, rationale='Final')

    def test_chain_gates_publication_in_order_with_parallel_steps_and_delegation(self):
        from ruleledger.persistence.approval_chains import ChainUnavailable, delegate, my_approvals
        from ruleledger.persistence.publication import PublicationRejected
        chain = self.define()
        self.assign()
        self.assertEqual(self.db.execute('SELECT chain_id,status FROM candidate_chains').fetchone(), (chain, 'in_progress'))
        with self.assertRaisesRegex(PublicationRejected, 'Waiting for the approval chain: Team lead'):
            self.final()
        self.assertEqual([a['step'] for a in my_approvals(self.db, **self.as_('lead'))], ['Team lead'])
        self.assertEqual(my_approvals(self.db, **self.as_('manager')), [])  # not its turn yet
        with self.assertRaisesRegex(ChainUnavailable, 'Nothing is waiting'):
            self.vote('manager')
        self.assertEqual(self.vote('lead'), 'in_progress')
        with self.assertRaisesRegex(ChainUnavailable, 'Nothing is waiting'):
            self.vote('lead')  # nobody votes twice
        self.assertEqual({a['step'] for a in my_approvals(self.db, **self.as_('client1'))}, {'Client'})
        with self.assertRaisesRegex(ChainUnavailable, 'Choose another'):
            delegate(self.db, **self.as_('client1'), candidate_id=self.candidate, step='Client', delegate_id='lead', rationale='Away')
        delegate(self.db, **self.as_('client1'), candidate_id=self.candidate, step='Client', delegate_id='deputy', rationale='On leave this week')
        self.assertEqual(my_approvals(self.db, **self.as_('deputy'))[0]['acting_for'], 'client1')
        self.assertEqual(self.vote('deputy'), 'in_progress')
        with self.assertRaisesRegex(PublicationRejected, 'Process manager'):
            self.final()
        self.assertEqual(self.vote('manager'), 'approved')
        self.assertEqual(self.db.execute('SELECT on_behalf_of FROM candidate_approval_votes WHERE principal_id=%s', ('deputy',)).fetchone(), ('client1',))
        publication = self.final()
        self.assertIsNotNone(publication)
        self.assertEqual(self.db.execute("SELECT count(*) FROM governance_audit WHERE action='approval_vote'").fetchone()[0], 3)

    def test_one_rejection_closes_the_review(self):
        from ruleledger.persistence.publication import PublicationRejected
        self.define()
        self.assign()
        self.vote('lead')
        self.assertEqual(self.vote('client2', approve=False), 'rejected')
        self.assertEqual(self.db.execute('SELECT status FROM candidate_reviews').fetchone(), ('rejected',))
        self.assertIn('Rejected at "Client"', self.db.execute("SELECT rationale FROM candidate_review_events WHERE action='rejected'").fetchone()[0])
        with self.assertRaises(PublicationRejected):
            self.final()

    def test_submitter_never_votes_and_chains_are_versioned(self):
        from ruleledger.persistence.approval_chains import ChainUnavailable, current_chains, define_chain
        first = self.define(steps=[dict(position=1, name='Owners', members=['owner', 'lead'], required=1)])
        self.assign()
        with self.assertRaisesRegex(ChainUnavailable, 'Nothing is waiting'):
            self.vote('owner')  # the owner submitted this change
        second = self.define()
        self.assertNotEqual(first, second)
        self.assertEqual(self.db.execute('SELECT chain_id FROM candidate_chains').fetchone(), (first,))  # keeps the chain it started with
        self.assertEqual([c['chain_id'] for c in current_chains(self.db, **self.as_('lead'))], [second])
        with self.assertRaisesRegex(ChainUnavailable, 'active owner or reviewer'):
            define_chain(self.db, **self.as_('owner'), risk='high', name='x', steps=[dict(position=1, name='Lead', members=['stranger'])])
        from ruleledger.persistence.publication import PublicationRejected
        with self.assertRaises(PublicationRejected):  # only owners define chains
            define_chain(self.db, **self.as_('lead'), risk='high', name='x', steps=[dict(position=1, name='Lead', members=['lead'])])

    def test_deadlines_remind_then_escalate_never_approve(self):
        from datetime import timedelta
        from ruleledger.persistence.approval_chains import pending_alerts, process_alerts, progress
        self.define()
        self.assign()
        started = self.db.execute('SELECT started_at FROM candidate_chains').fetchone()[0]
        self.assertEqual(process_alerts(self.db, 'a', now=started + timedelta(minutes=5)), 1)  # the step opened
        later = started + timedelta(days=5)
        self.assertEqual(process_alerts(self.db, 'a', now=later), 2)
        self.assertEqual(process_alerts(self.db, 'a', now=later), 0)  # idempotent
        alerts = {a['kind']: a['notify'] for a in pending_alerts(self.db, **self.as_('owner'))}
        self.assertEqual(alerts, {'opened': ['lead'], 'reminder': ['lead'], 'escalation': ['manager']})
        with self.db.cursor() as cur:
            step = progress(cur, ('a', 'ap'), self.candidate, now=later)['steps'][0]
        self.assertEqual((step['name'], step['status'], step['overdue']), ('Team lead', 'active', True))
        self.assertEqual(self.db.execute('SELECT status FROM candidate_chains').fetchone(), ('in_progress',))

    def test_no_chain_means_unchanged_review(self):
        self.assign()
        self.assertEqual(self.db.execute('SELECT count(*) FROM candidate_chains').fetchone()[0], 0)
        self.assertIsNotNone(self.final())

    # --- M48: approval by the size of the change (ADR-120) ------------------------------------------------------------
    def follow_up(self, statement, typed=None, kind='rule'):
        """A second change to the same rule, citing the same message."""
        from psycopg.types.json import Jsonb
        candidate = 'cand-' + uuid4().hex[:8]
        current = self.db.execute('SELECT id FROM claim_versions WHERE claim_id=%s AND retracted_at IS NULL', (self.claim,)).fetchone()
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,submitted_at,kind,typed_value,
            replaces_version_id) VALUES ('a','ap',%s,%s,%s,now()-interval '1 hour','owner',now(),%s,%s,%s)""",
                        (candidate, self.claim, statement, kind, Jsonb(typed) if typed else None, current[0] if current else None))
        self.db.execute("""INSERT INTO candidate_evidence SELECT organization_id,workspace_id,%s,source_id,revision_id,locator FROM candidate_evidence
            WHERE candidate_id=%s""", (candidate, self.candidate))
        return candidate

    def publish_first(self):
        self.assign()
        self.assertIsNotNone(self.final())

    def test_a_chain_applies_only_to_the_changes_it_names(self):
        from ruleledger.persistence.approval_chains import current_chains, define_chain
        define_chain(self.db, **self.as_('owner'), risk='normal', name='Value changes', applies_to=['change', 'retirement'],
                     steps=[dict(position=1, name='Team lead', members=['lead'])])
        self.assertEqual(current_chains(self.db, **self.as_('owner'))[0]['applies_to'], ['change', 'retirement'])
        self.publish_first()  # a new rule: the chain does not apply, the final review alone publishes it
        self.assertEqual(self.db.execute('SELECT change_size,routed FROM candidate_routing').fetchone(), ('new', 'not_applicable'))
        self.assertEqual(self.db.execute('SELECT count(*) FROM candidate_chains').fetchone()[0], 0)
        self.candidate = self.follow_up('Northwind price tolerance is now 5%.')
        self.assign()  # a change to the rule's meaning goes through the chain
        self.assertEqual(self.db.execute('SELECT change_size,routed FROM candidate_routing WHERE candidate_id=%s', (self.candidate,)).fetchone(),
                         ('change', 'chain'))
        from ruleledger.persistence.publication import PublicationRejected
        with self.assertRaisesRegex(PublicationRejected, 'Waiting for the approval chain'):
            self.final()

    def test_a_wording_only_change_skips_a_chain_that_excludes_it_and_the_reviewer_sees_who_said_so(self):
        from ruleledger.persistence.approval_chains import define_chain
        from ruleledger.persistence.human_review import assign_candidate, preview_candidate
        self.publish_first()
        define_chain(self.db, **self.as_('owner'), risk='normal', name='Meaning changes', applies_to=['new', 'change', 'retirement'],
                     steps=[dict(position=1, name='Team lead', members=['lead'])])
        self.candidate = self.follow_up('The price tolerance for Northwind is 3%.')
        assign_candidate(self.db, **self.as_('owner'), candidate_id=self.candidate, reviewer_id='ravi', rationale='Clearer words', wording_only=True)
        preview = preview_candidate(self.db, **self.as_('ravi'), candidate_id=self.candidate)
        self.assertEqual({k: preview['routing'][k] for k in ('change_size', 'declared_by', 'routed', 'chain_name')},
                         dict(change_size='wording', declared_by='owner', routed='not_applicable', chain_name='Meaning changes'))
        self.assertIsNone(preview['chain'])
        self.assertIsNotNone(self.final())

    def test_wording_only_is_refused_when_something_checkable_changes(self):
        from ruleledger.persistence.approval_chains import NotWordingOnly
        from ruleledger.persistence.human_review import assign_candidate
        with self.assertRaisesRegex(NotWordingOnly, 'new rule'):
            assign_candidate(self.db, **self.as_('owner'), candidate_id=self.candidate, reviewer_id='ravi', rationale='x', wording_only=True)
        self.assertEqual(self.db.execute('SELECT count(*) FROM candidate_reviews').fetchone()[0], 0)  # nothing was assigned
        self.publish_first()
        for typed, kind, reason in (({'type': 'percentage', 'number': 5}, 'rule', 'the value changes'), (None, 'practice', 'kind of rule'),
                                    (None, 'rule', '"3" becomes "5"')):  # the words carry a different number, typed value or not
            with self.subTest(reason=reason):
                self.candidate = self.follow_up('Northwind tolerance: 5%.', typed=typed, kind=kind)  # was 3%
                with self.assertRaisesRegex(NotWordingOnly, reason):
                    assign_candidate(self.db, **self.as_('owner'), candidate_id=self.candidate, reviewer_id='ravi', rationale='x', wording_only=True)
        self.assertEqual(self.db.execute('SELECT count(*) FROM candidate_routing').fetchone()[0], 1)  # only the first change's

    def test_a_proposal_mapped_onto_a_rule_in_force_replaces_it(self):
        """Before M48 the web form's change to an existing rule could not publish: it overlapped the current version."""
        from datetime import datetime, timezone
        from ruleledger.ingestion.proposals import stage_candidate
        self.publish_first()
        first = self.db.execute('SELECT id FROM claim_versions WHERE claim_id=%s', (self.claim,)).fetchone()[0]
        proposal = self.db.execute('SELECT id FROM extraction_proposals').fetchone()[0]
        self.db.execute('UPDATE extraction_proposals SET candidate_id=NULL')  # the same message, mapped again as a later change
        self.candidate = stage_candidate(self.db, organization_id='a', workspace_id='ap', proposal_id=proposal, owner_id='owner',
                                         claim_id=self.claim, confirmed_statement='Northwind price tolerance is 3% of line value.',
                                         valid_from=datetime(2026, 12, 10, 18, 30, tzinfo=timezone.utc))
        self.assertEqual(self.db.execute('SELECT replaces_version_id FROM candidates WHERE id=%s', (self.candidate,)).fetchone()[0], first)
        self.assign()
        self.assertIsNotNone(self.final())
        rows = self.db.execute("""SELECT statement,valid_to IS NULL FROM claim_versions WHERE claim_id=%s AND retracted_at IS NULL
            ORDER BY valid_from""", (self.claim,)).fetchall()
        self.assertEqual(rows, [('Northwind price tolerance is 3%.', False), ('Northwind price tolerance is 3% of line value.', True)])

    def test_over_and_under_is_never_only_wording(self):
        from ruleledger.persistence.approval_chains import NotWordingOnly
        from ruleledger.persistence.human_review import assign_candidate
        self.publish_first()
        self.db.execute("UPDATE claim_versions SET statement='Northwind invoices over 3% off the PO price need a call.'")
        self.candidate = self.follow_up('Northwind invoices under 3% off the PO price need a call.')
        with self.assertRaisesRegex(NotWordingOnly, 'Not only the wording: "over" becomes "under"'):
            assign_candidate(self.db, **self.as_('owner'), candidate_id=self.candidate, reviewer_id='ravi', rationale='x', wording_only=True)
        assign_candidate(self.db, **self.as_('owner'), candidate_id=self.candidate, reviewer_id='ravi', rationale='A real change')
        self.assertEqual(self.db.execute('SELECT change_size FROM candidate_routing WHERE candidate_id=%s', (self.candidate,)).fetchone()[0], 'change')

    def test_a_high_risk_chain_always_covers_wording_fixes(self):
        from ruleledger.persistence.approval_chains import ChainUnavailable, define_chain
        with self.assertRaisesRegex(ChainUnavailable, 'always applies to wording-only fixes'):
            define_chain(self.db, **self.as_('owner'), risk='high', name='Payments', applies_to=['new', 'change', 'retirement'],
                         steps=[dict(position=1, name='Controller', members=['lead'])])
        define_chain(self.db, **self.as_('owner'), risk='high', name='Payments', applies_to=['change', 'wording'],
                     steps=[dict(position=1, name='Controller', members=['lead'])])
