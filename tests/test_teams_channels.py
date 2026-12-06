"""Teams in team scope (M10e): channel messages as fetch signals, and approval cards in the approver's bot chat."""

import os
import unittest
from datetime import timedelta
from uuid import uuid4

import test_approval_chain as base

TEAM = '9b9b9b9b-1111-2222-3333-444444444444'
CHANNEL = '19:abc@thread.tacv2'
TENANT = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
LEAD_OBJECT = '0f0f0f0f-1111-2222-3333-444444444444'


class FakeBot:
    def __init__(self):
        self.sent = []

    def send(self, service_url, conversation_id, activity, *, reply_to_id=None):
        self.sent.append((service_url, conversation_id, activity))


class FakeSender:
    def __init__(self):
        self.sent = []

    def send(self, address, **message):
        self.sent.append((address, message))


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class TeamsChannelDatabaseTests(base.ApprovalChainDatabaseTests):
    test_chain_gates_publication_in_order_with_parallel_steps_and_delegation = None
    test_one_rejection_closes_the_review = None
    test_submitter_never_votes_and_chains_are_versioned = None
    test_deadlines_remind_then_escalate_never_approve = None
    test_no_chain_means_unchanged_review = None

    def setUp(self):
        super().setUp()
        from ruleledger.ingestion.microsoft_conversations import encode_part
        self.collection = f'{TEAM}!!{encode_part(CHANNEL)}'
        self.db.execute("""INSERT INTO connector_connections (organization_id,id,workspace_id,provider,collection_id,identity_issuer,approved_by)
            VALUES ('a','conn1','ap','microsoft-teams-channel',%s,'https://id.example','owner')""", (self.collection,))
        self.db.execute("""INSERT INTO connector_schedules (organization_id,connection_id,next_sync_at,next_refresh_at)
            VALUES ('a','conn1',now()+interval '1 hour',now()+interval '1 hour')""")
        for root in ('1001', '1002'):
            self.db.execute('INSERT INTO source_resources VALUES (%s,%s,%s)', ('a', f'teams:{root}', f'teams:{root}'))
            self.db.execute("""INSERT INTO connector_resources (organization_id,connection_id,provider_resource_id,source_id,status,observed_at)
                VALUES ('a','conn1',%s,%s,'access_revoked',now()-interval '1 minute')""", (root, f'teams:{root}'))

    def schedule(self):
        return self.db.execute("""SELECT next_sync_at<=clock_timestamp(),next_refresh_at<=clock_timestamp() FROM connector_schedules
            WHERE connection_id='conn1'""").fetchone()

    def test_a_reply_in_a_connected_channel_makes_its_thread_refresh_now(self):
        from ruleledger.persistence.teams_channels import signal_channel_message
        self.assertEqual(signal_channel_message(self.db, organization_id='a', team_id=TEAM, channel=CHANNEL, root_message_id='1002', reply=True), 1)
        self.assertEqual(self.schedule(), (False, True))
        requested = dict(self.db.execute('SELECT provider_resource_id,refresh_requested_at IS NOT NULL FROM connector_resources').fetchall())
        self.assertEqual(requested, {'1001': False, '1002': True})
        # The refresh takes the signalled thread first, although it was observed only a minute ago.
        from ruleledger.ingestion.connector_contract import ResourceSnapshot
        from ruleledger.persistence.connectors import refresh_one

        class Adapter:
            provider, collection_id, identity_issuer = 'microsoft-teams-channel', self.collection, 'https://id.example'
            asked = []

            def refresh_resource(self, resource_id):
                self.asked.append(resource_id)
                return ResourceSnapshot(resource_id, 'access_revoked')
        adapter = Adapter()
        self.assertTrue(refresh_one(self.db, organization_id='a', connection_id='conn1', adapter=adapter))
        self.assertEqual(adapter.asked, ['1002'])
        self.assertEqual(self.db.execute("SELECT refresh_requested_at FROM connector_resources WHERE provider_resource_id='1002'").fetchone(), (None,))
        self.assertFalse(refresh_one(self.db, organization_id='a', connection_id='conn1', adapter=adapter))  # nothing else is due yet

    def test_a_new_post_or_unknown_thread_makes_the_channel_sync_now(self):
        from ruleledger.persistence.teams_channels import signal_channel_message
        signal_channel_message(self.db, organization_id='a', team_id=TEAM, channel=CHANNEL, root_message_id='2001', reply=False)
        self.assertEqual(self.schedule(), (True, False))
        self.db.execute("UPDATE connector_schedules SET next_sync_at=now()+interval '1 hour'")
        signal_channel_message(self.db, organization_id='a', team_id=TEAM, channel=CHANNEL, root_message_id='3001', reply=True)  # unknown thread
        self.assertEqual(self.schedule(), (True, False))

    def test_unconnected_channels_and_bad_identifiers_are_ignored(self):
        from ruleledger.persistence.teams_channels import signal_channel_message
        for kwargs in (dict(team_id=TEAM, channel='19:other@thread.tacv2'), dict(team_id='not-a-guid', channel=CHANNEL),
                       dict(team_id=TEAM, channel="19:abc@thread.tacv2'; DROP TABLE x")):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(signal_channel_message(self.db, organization_id='a', root_message_id='1001', reply=True, **kwargs), 0)
        self.assertEqual(signal_channel_message(self.db, organization_id='a', team_id=TEAM, channel=CHANNEL, root_message_id='x1', reply=True), 0)
        self.db.execute("UPDATE connector_connections SET status='disconnected'")
        self.assertEqual(signal_channel_message(self.db, organization_id='a', team_id=TEAM, channel=CHANNEL, root_message_id='1001', reply=True), 0)
        self.assertEqual(self.schedule(), (False, False))

    def test_a_signal_never_postpones_a_due_run(self):
        from ruleledger.persistence.teams_channels import signal_channel_message
        self.db.execute("UPDATE connector_schedules SET next_sync_at=now()-interval '1 hour'")
        before = self.db.execute('SELECT next_sync_at FROM connector_schedules').fetchone()[0]
        signal_channel_message(self.db, organization_id='a', team_id=TEAM, channel=CHANNEL, root_message_id='4001', reply=False)
        self.assertEqual(self.db.execute('SELECT next_sync_at FROM connector_schedules').fetchone()[0], before)

    def test_the_least_privilege_governance_role_can_signal(self):
        from psycopg import sql
        from ruleledger.api.governance_database import INSERT, TABLES, UPDATE, check_governance_role
        from ruleledger.persistence.teams_channels import signal_channel_message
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
            self.assertEqual(signal_channel_message(self.db, organization_id='a', team_id=TEAM, channel=CHANNEL, root_message_id='1001', reply=True), 1)
            with self.assertRaises(Exception):
                self.db.execute("UPDATE connector_connections SET cursor='forged'")  # no wider write (status/pause: owner switch, M16)
        finally:
            self.db.execute('RESET ROLE')
            self.db.execute(sql.SQL('DROP OWNED BY {}').format(role))
            self.db.execute(sql.SQL('DROP ROLE {}').format(role))

    # ----------------------------------------------------------------------------- approval cards

    def teams_lead(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.teams_channels import remember_conversation, teams_issuer
        issuer = teams_issuer(TENANT)
        self.db.execute("INSERT INTO identity_bindings VALUES ('a',%s,%s,'lead',true)", (issuer, LEAD_OBJECT))
        self.db.execute("INSERT INTO principal_contacts (organization_id,principal_id,channel,address,set_by) VALUES ('a','lead','teams',%s,'owner')",
                        (LEAD_OBJECT,))
        teams_id = IdentityReference(issuer, LEAD_OBJECT)
        remember_conversation(self.db, organization_id='a', workspace_id='ap', identity=teams_id, service_url='https://smba.trafficmanager.net/in/',
                              conversation_id='a:lead-chat')
        stranger = IdentityReference(issuer, str(uuid4()))
        remember_conversation(self.db, organization_id='a', workspace_id='ap', identity=stranger, service_url='https://smba.trafficmanager.net/in/',
                              conversation_id='a:stranger')
        self.assertEqual(self.db.execute('SELECT count(*) FROM teams_conversations').fetchone()[0], 1)  # unlinked people are not kept
        return issuer, teams_id

    def chain(self):
        from ruleledger.persistence.approval_chains import define_chain
        self.db.execute("INSERT INTO notification_preferences (organization_id,workspace_id,principal_id,mode,channel) VALUES ('a','ap','lead','immediate','teams')")
        define_chain(self.db, **self.as_('owner'), risk='normal', name='Lead only', steps=[
            dict(position=1, name='Team lead', members=['lead'], deadline_days=1, escalate_to='manager')])
        self.assign()

    def deliver(self, issuer, detail):
        from ruleledger.persistence.approval_chains import process_alerts
        from ruleledger.persistence.approval_delivery import deliver_alerts
        bot, feed = FakeBot(), FakeSender()
        process_alerts(self.db, 'a')
        deliver_alerts(self.db, 'a', senders={'teams': feed}, app_url='https://rl.example', teams=dict(client=bot, issuer=issuer, detail=detail))
        return bot, feed

    def test_an_approver_votes_from_the_card_in_their_bot_chat(self):
        from ruleledger.persistence.approval_delivery import card_vote
        issuer, teams_id = self.teams_lead()
        self.chain()
        bot, feed = self.deliver(issuer, 'full')
        self.assertEqual(feed.sent, [])  # the card replaces the activity-feed notice
        (service, conversation, card), = bot.sent
        self.assertEqual((service, conversation), ('https://smba.trafficmanager.net/in/', 'a:lead-chat'))
        content = card['attachments'][0]['content']
        self.assertIn('Northwind price tolerance is 3%.', str(content['body']))
        data = content['actions'][0]['data']
        self.assertEqual(card_vote(self.db, organization_id='a', workspace_id='ap', identity=teams_id, candidate_id=data['candidate_id'],
                                   step=data['step'], marker=data['marker'], approve=True, rationale='Matches the chat'), 'approved')
        self.assertEqual(self.db.execute("SELECT principal_id,via FROM candidate_approval_votes").fetchone(), ('lead', 'app'))

    def test_a_card_for_an_edited_change_cannot_be_used(self):
        from ruleledger.persistence.approval_chains import ChainUnavailable
        from ruleledger.persistence.approval_delivery import card_vote
        issuer, teams_id = self.teams_lead()
        self.chain()
        bot, _ = self.deliver(issuer, 'full')
        data = bot.sent[0][2]['attachments'][0]['content']['actions'][0]['data']
        self.db.execute("UPDATE candidates SET statement='Northwind price tolerance is 5%.'")
        with self.assertRaisesRegex(ChainUnavailable, 'edited'):
            card_vote(self.db, organization_id='a', workspace_id='ap', identity=teams_id, candidate_id=data['candidate_id'],
                      step=data['step'], marker=data['marker'], approve=True, rationale='ok')
        self.assertEqual(self.db.execute('SELECT count(*) FROM candidate_approval_votes').fetchone()[0], 0)

    def test_link_detail_sends_a_card_without_the_rule_or_buttons(self):
        issuer, _ = self.teams_lead()
        self.chain()
        bot, _ = self.deliver(issuer, 'link')
        content = bot.sent[0][2]['attachments'][0]['content']
        self.assertNotIn('3%', str(content))
        self.assertEqual([a['title'] for a in content['actions']], ['Open in Ruleledger'])

    def test_people_who_never_chatted_with_the_bot_get_the_activity_feed_notice(self):
        from ruleledger.persistence.teams_channels import teams_issuer
        self.db.execute("INSERT INTO principal_contacts (organization_id,principal_id,channel,address,set_by) VALUES ('a','lead','teams',%s,'owner')",
                        (LEAD_OBJECT,))
        self.chain()
        bot, feed = self.deliver(teams_issuer(TENANT), 'full')
        self.assertEqual(bot.sent, [])
        self.assertEqual([(a, m['subject']) for a, m in feed.sent], [(LEAD_OBJECT, 'Approval needed - Team lead')])


if __name__ == '__main__':
    unittest.main()
