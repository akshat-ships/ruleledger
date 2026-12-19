import os
import re
from uuid import uuid4
import unittest
from datetime import timedelta

from ruleledger.domain.approval_chain import ChainInvalid, Step, check_people, validate
from ruleledger.persistence.approval_delivery import TOKEN, render_client, render_internal

import test_approval_chain as base


class ClientRuleTests(unittest.TestCase):
    def test_client_approvers_only_in_client_steps(self):
        clients = frozenset({'client-x'})
        check_people(validate([Step(1, 'Client', frozenset({'client-x', 'lead'}), external=True, share_evidence=True)]), clients)
        for bad in ([Step(1, 'Lead', frozenset({'client-x'}))],
                    [Step(1, 'Client', frozenset({'lead'}), external=True, escalate_to='client-x')],
                    [Step(1, 'Lead', frozenset({'lead'}), share_evidence=True)]):
            with self.subTest(bad=bad), self.assertRaises(ChainInvalid):
                check_people(validate(bad), clients)

    def test_messages_carry_no_rule_text_and_the_token_only_after_the_hash(self):
        from datetime import datetime, timezone
        due = datetime(2026, 12, 9, 4, 0, tzinfo=timezone.utc)
        internal = render_internal('reminder', 'Team lead', due, 'https://rl.example')
        self.assertEqual(internal['link'], 'https://rl.example/review?tab=approvals')
        self.assertIn('Reminder', internal['text'])
        client = render_client('opened', 'Anita', 'Northwind', 'Client', due, due + timedelta(days=7), 'https://rl.example', 'a' * 43)
        self.assertEqual(client['link'], 'https://rl.example/approve#t=' + 'a' * 43)
        self.assertNotIn('\n', client['subject'])
        self.assertIn('works once', client['text'])
        self.assertTrue(TOKEN.fullmatch('a' * 43))


class FakeSender:
    def __init__(self):
        self.sent = []

    def send(self, address, *, subject, text, link, preview):
        self.sent.append(dict(address=address, subject=subject, text=text, link=link))


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class ClientApproverDatabaseTests(base.ApprovalChainDatabaseTests):
    """Reuses the chain fixture (one staged Northwind change); adds a client approver who has no sign-in."""

    # The chain's own tests run in test_approval_chain; not again here.
    test_chain_gates_publication_in_order_with_parallel_steps_and_delegation = None
    test_one_rejection_closes_the_review = None
    test_submitter_never_votes_and_chains_are_versioned = None
    test_deadlines_remind_then_escalate_never_approve = None
    test_no_chain_means_unchanged_review = None

    def setUp(self):
        super().setUp()
        from ruleledger.persistence.approval_delivery import add_client_approver
        self.anita = add_client_approver(self.db, **self.as_('owner'), display_name='Anita Rao', company='Northwind', email='anita@northwind.example')
        self.db.execute("INSERT INTO principal_contacts (organization_id,principal_id,channel,address,set_by) VALUES ('a','lead','email','lead@firm.example','owner')")
        self.db.execute("INSERT INTO principal_contacts (organization_id,principal_id,channel,address,set_by) VALUES ('a','manager','email','mgr@firm.example','owner')")

    def client_chain(self, share=False):
        from ruleledger.persistence.approval_chains import define_chain
        return define_chain(self.db, **self.as_('owner'), risk='normal', name='Northwind sign-off', steps=[
            dict(position=1, name='Team lead', members=['lead'], deadline_days=1, escalate_to='manager'),
            dict(position=2, name='Client', members=[self.anita], deadline_days=2, external=True, share_evidence=share)])

    def deliver(self, senders):
        from ruleledger.persistence.approval_chains import process_alerts
        from ruleledger.persistence.approval_delivery import deliver_alerts
        process_alerts(self.db, 'a')
        return deliver_alerts(self.db, 'a', senders=senders, app_url='https://rl.example')

    def token(self, message):
        return re.search(r'#t=([A-Za-z0-9_-]{43})', message['text']).group(1)

    def test_client_approves_by_link_sent_by_email(self):
        from ruleledger.persistence.approval_delivery import LinkUnavailable, link_decide, link_preview
        self.client_chain()
        self.assign()
        email = FakeSender()
        self.assertEqual(self.deliver({'email': email}), 1)
        self.assertEqual([(m['address'], m['subject']) for m in email.sent], [('lead@firm.example', 'Approval needed - Team lead')])
        self.vote('lead')
        self.assertEqual(self.deliver({'email': email}), 1)
        to_client = email.sent[-1]
        self.assertEqual(to_client['address'], 'anita@northwind.example')
        self.assertNotIn('3%', to_client['text'])  # never the rule text
        token = self.token(to_client)
        self.assertEqual(self.db.execute('SELECT count(*) FROM approval_links WHERE token_sha256=%s', (token,)).fetchone()[0], 0)  # hash only
        preview = link_preview(self.db, organization_id='a', token=token)
        self.assertEqual((preview['approver'], preview['company'], preview['step']), ('Anita Rao', 'Northwind', 'Client'))
        self.assertEqual(preview['statement'], 'Northwind price tolerance is 3%.')
        self.assertEqual(preview['passages'], [])  # evidence not shared with this step
        with self.assertRaises(Exception):
            link_decide(self.db, organization_id='a', token=token, decision_digest='0' * 64, approve=True, rationale='ok')
        self.assertEqual(link_decide(self.db, organization_id='a', token=token, decision_digest=preview['decision_digest'],
                                     approve=True, rationale='Agreed with our AP head'), 'approved')
        with self.assertRaises(LinkUnavailable):
            link_preview(self.db, organization_id='a', token=token)  # used up
        self.assertEqual(self.db.execute('SELECT via,principal_id FROM candidate_approval_votes WHERE step_name=%s', ('Client',)).fetchone(),
                         ('link', self.anita))
        self.assertIsNotNone(self.final())  # chain approved, final reviewer publishes

    def test_client_rejection_rejects_and_links_cannot_be_guessed_or_reused(self):
        from ruleledger.persistence.approval_delivery import LinkUnavailable, link_decide, link_preview
        self.client_chain(share=True)
        self.assign()
        self.vote('lead')
        email = FakeSender()
        self.deliver({'email': email})
        token = self.token(email.sent[-1])
        for bad in ('x' * 43, 'short', token[:-1] + ('A' if token[-1] != 'A' else 'B')):
            with self.subTest(bad=bad), self.assertRaises(LinkUnavailable):
                link_preview(self.db, organization_id='a', token=bad)
        with self.assertRaises(LinkUnavailable):
            link_preview(self.db, organization_id='other', token=token)  # another organization
        preview = link_preview(self.db, organization_id='a', token=token)
        self.assertEqual(len(preview['passages']), 1)  # shared with this step
        self.assertEqual(link_decide(self.db, organization_id='a', token=token, decision_digest=preview['decision_digest'],
                                     approve=False, rationale='3% is too high for us'), 'rejected')
        self.assertEqual(self.db.execute('SELECT status FROM candidate_reviews').fetchone(), ('rejected',))

    def test_owner_shares_a_link_when_email_is_not_set_up_and_reminders_rotate_it(self):
        from ruleledger.persistence.approval_chains import ChainUnavailable, process_alerts, progress
        from ruleledger.persistence.approval_delivery import LinkUnavailable, deliver_alerts, link_decide, link_preview, share_link
        self.client_chain()
        self.assign()
        with self.assertRaisesRegex(ChainUnavailable, 'nothing waiting'):
            share_link(self.db, **self.as_('owner'), candidate_id=self.candidate, step='Client', principal_id=self.anita)  # not its turn
        self.vote('lead')
        teams_only = FakeSender()
        self.deliver({'teams': teams_only})
        self.assertEqual(teams_only.sent, [])  # no e-mail configured: the client gets nothing, the owner can share a link
        from ruleledger.persistence.publication import PublicationRejected
        with self.assertRaises(PublicationRejected):
            share_link(self.db, **self.as_('lead'), candidate_id=self.candidate, step='Client', principal_id=self.anita)  # owners only
        first = share_link(self.db, **self.as_('owner'), candidate_id=self.candidate, step='Client', principal_id=self.anita)['token']
        second = share_link(self.db, **self.as_('owner'), candidate_id=self.candidate, step='Client', principal_id=self.anita)['token']
        with self.assertRaises(LinkUnavailable):
            link_preview(self.db, organization_id='a', token=first)  # replaced
        started = self.db.execute("SELECT max(recorded_at) FROM candidate_approval_votes").fetchone()[0]
        from ruleledger.domain.review_targets import add_working_days
        reminder_due = started + (add_working_days(started, 2) - started) / 2  # half the client step's 2 working days
        process_alerts(self.db, 'a', now=reminder_due + timedelta(minutes=1))  # reminder for the client step, on any weekday
        email = FakeSender()
        deliver_alerts(self.db, 'a', senders={'email': email}, app_url='https://rl.example')
        reminder = next(m for m in email.sent if m['address'] == 'anita@northwind.example')
        self.assertIn('no longer work', reminder['text'])
        with self.assertRaises(LinkUnavailable):
            link_preview(self.db, organization_id='a', token=second)  # the reminder carries a fresh link
        fresh = self.token(reminder)
        preview = link_preview(self.db, organization_id='a', token=fresh)
        link_decide(self.db, organization_id='a', token=fresh, decision_digest=preview['decision_digest'], approve=True, rationale='Fine')
        with self.db.cursor() as cur:
            client_step = progress(cur, ('a', 'ap'), self.candidate)['steps'][1]
        self.assertEqual(client_step['votes'][0]['via'], 'link')
        self.assertEqual(progress(self.db.cursor(), ('a', 'ap'), self.candidate)['people'], {self.anita: 'Anita Rao (Northwind)'})

    def test_a_vote_through_a_shared_link_is_marked_as_such(self):
        from ruleledger.persistence.approval_delivery import link_decide, link_preview, share_link
        self.client_chain()
        self.assign()
        self.vote('lead')
        token = share_link(self.db, **self.as_('owner'), candidate_id=self.candidate, step='Client', principal_id=self.anita)['token']
        preview = link_preview(self.db, organization_id='a', token=token)
        link_decide(self.db, organization_id='a', token=token, decision_digest=preview['decision_digest'], approve=True, rationale='Yes')
        self.assertEqual(self.db.execute('SELECT via FROM candidate_approval_votes WHERE principal_id=%s', (self.anita,)).fetchone(), ('shared_link',))
        self.assertEqual(self.db.execute("SELECT count(*) FROM governance_audit WHERE action='share_approval_link'").fetchone()[0], 1)

    def test_removed_client_approvers_lose_their_links(self):
        from ruleledger.persistence.approval_delivery import LinkUnavailable, link_preview, list_client_approvers, remove_client_approver, share_link
        self.client_chain()
        self.assign()
        self.vote('lead')
        token = share_link(self.db, **self.as_('owner'), candidate_id=self.candidate, step='Client', principal_id=self.anita)['token']
        self.assertEqual(list_client_approvers(self.db, **self.as_('lead'))[0]['email'], 'a***@northwind.example')
        remove_client_approver(self.db, **self.as_('owner'), principal_id=self.anita, rationale='Left Northwind')
        with self.assertRaises(LinkUnavailable):
            link_preview(self.db, organization_id='a', token=token)
        self.assertEqual(list_client_approvers(self.db, **self.as_('owner')), [])

    def test_internal_alerts_respect_in_app_choice_and_escalate(self):
        from ruleledger.persistence.approval_chains import process_alerts
        from ruleledger.persistence.approval_delivery import deliver_alerts
        self.client_chain()
        self.assign()
        self.db.execute("INSERT INTO notification_preferences (organization_id,workspace_id,principal_id,mode,channel) VALUES ('a','ap','lead','in_app','email')")
        email = FakeSender()
        self.deliver({'email': email})
        self.assertEqual(email.sent, [])  # the lead chose in-app only
        self.assertEqual(self.db.execute("SELECT delivered_to FROM candidate_step_alerts WHERE kind='opened'").fetchone(), (0,))
        started = self.db.execute('SELECT started_at FROM candidate_chains').fetchone()[0]
        process_alerts(self.db, 'a', now=started + timedelta(days=5))
        deliver_alerts(self.db, 'a', senders={'email': email}, app_url='https://rl.example')
        self.assertEqual([(m['address'], m['subject']) for m in email.sent], [('mgr@firm.example', 'Approval overdue - Team lead')])
        self.assertEqual(deliver_alerts(self.db, 'a', senders={'email': email}, app_url='https://rl.example'), 0)  # each alert once

    def test_failed_send_is_retried(self):
        from ruleledger.persistence.approval_delivery import deliver_alerts
        self.client_chain()
        self.assign()

        class Broken:
            def send(self, *a, **k):
                raise OSError('SES down')
        from ruleledger.persistence.approval_chains import process_alerts
        process_alerts(self.db, 'a')
        self.assertEqual(deliver_alerts(self.db, 'a', senders={'email': Broken()}, app_url='https://rl.example'), 0)
        self.assertEqual(self.db.execute('SELECT delivered_at FROM candidate_step_alerts').fetchone(), (None,))
        email = FakeSender()
        self.assertEqual(deliver_alerts(self.db, 'a', senders={'email': email}, app_url='https://rl.example'), 1)

    def test_chain_rules_for_client_approvers(self):
        from ruleledger.persistence.approval_chains import ChainUnavailable, current_chains, define_chain
        with self.assertRaisesRegex(ChainUnavailable, 'not a client step'):
            define_chain(self.db, **self.as_('owner'), risk='high', name='x', steps=[dict(position=1, name='Lead', members=[self.anita])])
        with self.assertRaisesRegex(ChainUnavailable, 'escalates to someone in this workspace'):
            define_chain(self.db, **self.as_('owner'), risk='high', name='x', steps=[
                dict(position=1, name='Client', members=['lead'], external=True, escalate_to=self.anita)])
        self.client_chain(share=True)
        chain = current_chains(self.db, **self.as_('lead'))[0]
        self.assertEqual(chain['people'], {self.anita: 'Anita Rao (Northwind)'})
        self.assertTrue(chain['steps'][1]['share_evidence'])
        import psycopg
        self.assertTrue(self.anita.startswith('rl-client-'))
        for statement in ("INSERT INTO identity_bindings VALUES ('a','https://id.example','anita',%s,true)",
                          "INSERT INTO workspace_memberships VALUES ('a','ap',%s,'owner',true)"):
            with self.subTest(statement=statement), self.assertRaises(psycopg.errors.CheckViolation):
                self.db.execute(statement, (self.anita,))  # a client approver can never sign in or join the workspace
        from ruleledger.persistence.approval_delivery import add_client_approver
        with self.assertRaisesRegex(ChainUnavailable, 'already exists'):
            add_client_approver(self.db, **self.as_('owner'), display_name='A', company='N', email='ANITA@northwind.example')

    def test_the_least_privilege_governance_role_can_run_the_client_flow(self):
        from psycopg import sql
        from ruleledger.api.governance_database import INSERT, TABLES, UPDATE, check_governance_role
        from ruleledger.persistence.approval_delivery import add_client_approver, link_decide, link_preview, share_link
        self.client_chain()
        self.assign()
        self.vote('lead')
        role = sql.Identifier('ruleledger_governance_' + uuid4().hex)
        self.db.execute(sql.SQL('CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS').format(role))
        try:
            self.db.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(self.schema), role))
            self.db.execute(sql.SQL('GRANT SELECT ON {} TO {}').format(sql.SQL(',').join(sql.Identifier(t) for t in TABLES), role))
            for action, grants in (('INSERT', INSERT), ('UPDATE', UPDATE)):
                for table, cols in grants.items():
                    self.db.execute(sql.SQL('GRANT {} ({}) ON {} TO {}').format(sql.SQL(action), sql.SQL(',').join(sql.Identifier(c) for c in cols),
                                                                               sql.Identifier(table), role))
            self.db.execute(sql.SQL('SET ROLE {}').format(role))
            self.db.execute("SELECT set_config('ruleledger.organization_id','a',false)")
            check_governance_role(self.db)
            add_client_approver(self.db, **self.as_('owner'), display_name='Vikram', company='Contoso', email='vikram@contoso.example')
            token = share_link(self.db, **self.as_('owner'), candidate_id=self.candidate, step='Client', principal_id=self.anita)['token']
            preview = link_preview(self.db, organization_id='a', token=token)
            self.assertEqual(link_decide(self.db, organization_id='a', token=token, decision_digest=preview['decision_digest'],
                                         approve=True, rationale='Yes'), 'approved')
            with self.assertRaises(Exception):
                self.db.execute('DELETE FROM approval_links')
        finally:
            self.db.execute('RESET ROLE')
            self.db.execute(sql.SQL('DROP OWNED BY {}').format(role))
            self.db.execute(sql.SQL('DROP ROLE {}').format(role))

    # The base class's tests run again here unchanged; that is intended (the chain must behave the same with clients registered).


if __name__ == '__main__':
    unittest.main()
