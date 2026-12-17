"""Connections screen (M14): links people already have become canonical collections; owners see status and freshness."""

import os
from pathlib import Path
import unittest
from uuid import uuid4

TEAM = '3f2a9c1e-8b7d-4c6e-9a1b-2d3c4e5f6a7b'
CHANNEL = '19:abc123DEF@thread.tacv2'
TEAMS_LINK = f'https://teams.microsoft.com/l/channel/19%3aabc123DEF%40thread.tacv2/AP%20Northwind?groupId={TEAM}&tenantId=aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
SLACK_LINK = 'https://app.slack.com/client/T0RULES1/C0APFLOOR'


class LinkTests(unittest.TestCase):
    def test_links_people_can_copy(self):
        from ruleledger.ingestion.microsoft_conversations import TeamsChannelAdapter
        from ruleledger.persistence.connections import collection_for
        self.assertEqual(collection_for('microsoft-teams-channel', link=TEAMS_LINK),
                         TeamsChannelAdapter(team_id=TEAM, channel=CHANNEL, reader=None).collection_id)
        self.assertEqual(collection_for('slack-channel', link=SLACK_LINK), 'T0RULES1!!C0APFLOOR')
        self.assertEqual(collection_for('microsoft-drive', collection_id='b!drive'), 'b!drive')

    def test_wrong_links_get_guidance(self):
        from ruleledger.persistence.connections import TargetInvalid, collection_for
        for provider, link, hint in (('microsoft-teams-channel', 'https://evil.example/l/channel/x/y?groupId=z', 'Get link to channel'),
                                     ('microsoft-teams-channel', f'http://teams.microsoft.com/l/channel/x/y?groupId={TEAM}', 'as copied'),
                                     ('microsoft-teams-channel', f'https://teams.microsoft.com/l/channel/not-a-channel/x?groupId={TEAM}', 'does not name'),
                                     ('slack-channel', 'https://acme.slack.com/archives/C0APFLOOR', 'app.slack.com'),
                                     ('slack-channel', 'https://app.slack.com/client/T0RULES1/D0DIRECT', 'does not name'),
                                     ('microsoft-mailbox', 'https://outlook.office.com/mail/', 'identifier')):
            with self.subTest(link=link), self.assertRaisesRegex(TargetInvalid, hint):
                collection_for(provider, link=link)


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class ConnectionDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.persistence.authorization import IdentityReference
        self.db = psycopg.connect(os.environ['RULELEDGER_TEST_DATABASE_URL'], autocommit=True)
        self.schema = 'ruleledger_test_' + uuid4().hex
        self.addCleanup(self.db.close)
        self.db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.db.execute, sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        self.db.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(self.schema)))
        for migration in sorted((Path(__file__).resolve().parents[1] / 'backend/migrations').glob('*.sql')):
            self.db.execute(migration.read_text())
        self.db.execute("SELECT set_config('ruleledger.organization_id','a',false)")
        self.db.execute("INSERT INTO organizations VALUES ('a','A')")
        self.db.execute("INSERT INTO workspaces VALUES ('a','ap','AP')")
        for principal, role in (('owner', 'owner'), ('admin', 'owner'), ('ravi', 'employee')):
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://id.example',%s,%s,true)", (principal, principal))
        self.who = lambda p: dict(organization_id='a', workspace_id='ap', identity=IdentityReference('https://id.example', p))

    def test_request_by_link_then_see_it_go_live(self):
        from ruleledger.persistence.connections import list_connections, request_connection
        from ruleledger.persistence.publication import PublicationRejected
        result = request_connection(self.db, **self.who('owner'), provider='slack-channel', label='Northwind AP channel', link=SLACK_LINK, authorized=True)
        self.assertEqual(result['status'], 'awaiting_admin_validation')
        with self.assertRaises(PublicationRejected):
            request_connection(self.db, **self.who('ravi'), provider='slack-channel', label='x', link=SLACK_LINK, authorized=True)
        (row,) = list_connections(self.db, **self.who('owner'))
        self.assertEqual((row['label'], row['kind'], row['status'], row['sources']), ('Northwind AP channel', 'Slack channel', 'awaiting_admin_validation', 0))
        self.db.execute("INSERT INTO connector_admin_reviews (organization_id,workspace_id,request_id,reviewed_by,approved) VALUES ('a','ap',%s,'admin',true)",
                        (result['request_id'],))
        self.db.execute("""INSERT INTO connector_connections (organization_id,id,workspace_id,provider,collection_id,identity_issuer,approved_by)
            VALUES ('a','conn1','ap','slack-channel','T0RULES1!!C0APFLOOR','urn:ruleledger:slack:T0RULES1','owner')""")
        self.db.execute("INSERT INTO connector_schedules (organization_id,connection_id,sync_failures,last_error) VALUES ('a','conn1',2,'throttled')")
        self.db.execute("""INSERT INTO connector_activations (organization_id,workspace_id,request_id,connection_id,provider,collection_id,slack_team_id,verified_at)
            VALUES ('a','ap',%s,'conn1','slack-channel','T0RULES1!!C0APFLOOR','T0RULES1',now())""", (result['request_id'],))
        (row,) = list_connections(self.db, **self.who('owner'))
        self.assertEqual((row['status'], row['failures'], row['last_error']), ('active', 2, 'throttled'))

    def test_a_label_is_required(self):
        from ruleledger.persistence.connections import TargetInvalid, request_connection
        with self.assertRaises(TargetInvalid):
            request_connection(self.db, **self.who('owner'), provider='slack-channel', label='  ', link=SLACK_LINK, authorized=True)

    def _live_with_a_published_rule(self):
        """A live Slack connection whose one thread is the evidence of a published rule everyone can read."""
        from ruleledger.persistence.connections import request_connection
        from ruleledger.persistence.human_review import assign_candidate, decide_candidate, preview_candidate
        request = request_connection(self.db, **self.who('owner'), provider='slack-channel', label='AP floor', link=SLACK_LINK, authorized=True)['request_id']
        self.db.execute("INSERT INTO principals VALUES ('a','priya',true)")
        self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap','priya','reviewer',true)")
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://id.example','priya','priya',true)")
        self.db.execute("INSERT INTO connector_admin_reviews (organization_id,workspace_id,request_id,reviewed_by,approved) VALUES ('a','ap',%s,'admin',true)",
                        (request,))
        self.db.execute("""INSERT INTO connector_connections (organization_id,id,workspace_id,provider,collection_id,identity_issuer,approved_by)
            VALUES ('a','conn1','ap','slack-channel','T0RULES1!!C0APFLOOR','urn:ruleledger:slack:T0RULES1','owner')""")
        self.db.execute("INSERT INTO connector_schedules (organization_id,connection_id,next_sync_at) VALUES ('a','conn1',now()+interval '1 hour')")
        self.db.execute("""INSERT INTO connector_activations (organization_id,workspace_id,request_id,connection_id,provider,collection_id,slack_team_id,verified_at)
            VALUES ('a','ap',%s,'conn1','slack-channel','T0RULES1!!C0APFLOOR','T0RULES1',now())""", (request,))
        self.db.execute("INSERT INTO source_resources VALUES ('a','thread','connector:thread')")
        self.db.execute("INSERT INTO source_revisions (organization_id,source_id,id,content_sha256,received_at) VALUES ('a','thread','r1',%s,now())", ('0' * 64,))
        self.db.execute("INSERT INTO workspace_sources VALUES ('a','ap','thread')")
        self.db.execute("""INSERT INTO connector_resources (organization_id,connection_id,provider_resource_id,source_id,current_revision_id,status,observed_at)
            VALUES ('a','conn1','1700000000.0001','thread','r1','active',now())""")
        for person in ('owner', 'priya', 'ravi', 'admin'):
            self.db.execute("INSERT INTO revision_access_grants VALUES ('a','thread','r1',%s,now()+interval '1 day',NULL)", (person,))
        self.db.execute("INSERT INTO claims (organization_id,workspace_id,id) VALUES ('a','ap','claim1')")
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,submitted_at)
            VALUES ('a','ap','cand1','claim1','Payments over 5 lakh need the CFO.','2026-01-01','owner',now())""")
        self.db.execute("INSERT INTO candidate_evidence VALUES ('a','ap','cand1','thread','r1','line:1')")
        assign_candidate(self.db, **self.who('owner'), candidate_id='cand1', reviewer_id='priya', rationale='route')
        preview = preview_candidate(self.db, **self.who('priya'), candidate_id='cand1')
        decide_candidate(self.db, **self.who('priya'), candidate_id='cand1', decision_digest=preview['decision_digest'], approve=True, rationale='Checked')
        return request

    def _visible_to(self, person):
        from datetime import datetime, timezone
        from ruleledger.persistence.knowledge_read import read_claim
        now = datetime.now(timezone.utc)
        return read_claim(self.db, **self.who(person), claim_id='claim1', valid_at=now, known_at=now, context={}) is not None

    def test_each_connection_shows_its_scope_freshness_and_what_the_filter_did(self):
        from ruleledger.persistence.connections import list_connections
        self._live_with_a_published_rule()
        self.db.execute("SET session_replication_role = replica")  # triage rows without parsed blocks; the counts are what's tested
        for unit, label in (('m1', 'decision'), ('m2', 'proposal'), ('m3', 'question'), ('m4', 'discussion'), ('m5', 'noise'), ('m6', 'spoof')):
            self.db.execute("""INSERT INTO message_triage (organization_id,workspace_id,source_id,revision_id,unit,locators,label,method,prompt_version)
                VALUES ('a','ap','thread','r1',%s,ARRAY[%s],%s,'rule','v1')""", (unit, unit, label))
        self.db.execute("""INSERT INTO message_triage (organization_id,workspace_id,source_id,revision_id,unit,locators,label,method,prompt_version,decided_at)
            VALUES ('a','ap','thread','r1','old',ARRAY['old'],'noise','rule','v1',now()-interval '40 days')""")  # outside the 30 days
        self.db.execute("SET session_replication_role = DEFAULT")
        (row,) = list_connections(self.db, **self.who('owner'))
        self.assertEqual(row['collection_id'], 'T0RULES1!!C0APFLOOR')
        self.assertEqual(row['triage_30d'], dict(kept=2, questions=1, discussion=1, dropped=2))
        self.assertEqual(row['changed_7d'], 1)
        self.assertIsNotNone(row['last_change_at'])
        self.assertIsNotNone(row['next_sync_at'])
        self.assertEqual(row['waiting'], 0)

    def test_a_request_not_yet_live_has_no_filter_numbers(self):
        from ruleledger.persistence.connections import list_connections, request_connection
        request_connection(self.db, **self.who('owner'), provider='slack-channel', label='AP floor', link=SLACK_LINK, authorized=True)
        (row,) = list_connections(self.db, **self.who('owner'))
        self.assertEqual((row['triage_30d'], row['last_change_at'], row['changed_7d']), (None, None, 0))

    def test_pause_stops_fetching_and_keeps_rules_resume_catches_up(self):
        from ruleledger.persistence.connections import list_connections, set_paused
        from ruleledger.persistence.connector_scheduler import claim
        from ruleledger.persistence.connector_signals import signal
        from ruleledger.persistence.publication import PublicationRejected
        request = self._live_with_a_published_rule()
        with self.assertRaises(PublicationRejected):
            set_paused(self.db, **self.who('ravi'), request_id=request, paused=True)  # owners only
        self.assertTrue(set_paused(self.db, **self.who('owner'), request_id=request, paused=True)['changed'])
        self.assertFalse(set_paused(self.db, **self.who('owner'), request_id=request, paused=True)['changed'])
        self.assertIsNotNone(list_connections(self.db, **self.who('owner'))[0]['paused_at'])
        self.db.execute("UPDATE connector_schedules SET next_sync_at=now()-interval '1 minute'")
        self.assertIsNone(claim(self.db, 'a'))  # due, but paused: nothing is fetched
        self.assertEqual(signal(self.db, organization_id='a', provider='slack-channel', collection_id='T0RULES1!!C0APFLOOR',
                                resource_id='1700000000.0001', reply=True), 0)  # provider signals are ignored
        self.assertTrue(self._visible_to('ravi'))  # what was read stays citable
        self.db.execute("UPDATE connector_schedules SET next_sync_at=now()+interval '1 hour'")
        set_paused(self.db, **self.who('owner'), request_id=request, paused=False)
        self.assertIsNone(list_connections(self.db, **self.who('owner'))[0]['paused_at'])
        self.assertEqual(claim(self.db, 'a').connection_id, 'conn1')  # resumed: fetches what was missed now
        actions = [r[0] for r in self.db.execute("SELECT action FROM governance_audit ORDER BY recorded_at")]
        self.assertEqual(actions[-2:], ['connection_paused', 'connection_resumed'])

    def test_disconnect_shows_what_goes_and_needs_the_count_confirmed(self):
        from ruleledger.persistence.connections import (ConnectionStateConflict, ConnectionUnavailable, TargetInvalid,
                                                        disconnect_connection, disconnect_impact, list_connections, set_paused)
        request = self._live_with_a_published_rule()
        impact = disconnect_impact(self.db, **self.who('owner'), request_id=request)
        self.assertEqual((impact['sources'], impact['rules'], impact['examples']), (1, 1, ['Payments over 5 lakh need the CFO.']))
        with self.assertRaises(ConnectionUnavailable):
            disconnect_impact(self.db, **self.who('owner'), request_id='nope')
        with self.assertRaises(TargetInvalid):
            disconnect_connection(self.db, **self.who('owner'), request_id=request, expected_rules=1, reason='')
        with self.assertRaisesRegex(ConnectionStateConflict, '1 current rules'):
            disconnect_connection(self.db, **self.who('owner'), request_id=request, expected_rules=0, reason='Channel archived')
        self.assertTrue(self._visible_to('ravi'))  # a refused disconnect changes nothing
        result = disconnect_connection(self.db, **self.who('owner'), request_id=request, expected_rules=1, reason='Channel archived')
        self.assertEqual(result, {'request_id': request, 'status': 'disconnected', 'rules_withdrawn': 1})
        self.assertFalse(self._visible_to('ravi'))  # evidence no longer readable, so the rule is not answered from
        self.assertEqual(list_connections(self.db, **self.who('owner'))[0]['status'], 'disconnected')
        with self.assertRaises(ConnectionStateConflict):
            set_paused(self.db, **self.who('owner'), request_id=request, paused=True)
        with self.assertRaises(ConnectionStateConflict):
            disconnect_connection(self.db, **self.who('owner'), request_id=request, expected_rules=0, reason='again')
        (details,) = self.db.execute("SELECT details FROM governance_audit WHERE action='connection_disconnected'").fetchone()
        self.assertEqual((details['rules_withdrawn'], details['claims'], details['reason']), (1, ['claim1'], 'Channel archived'))

    def test_the_least_privilege_governance_role_can_pause_and_disconnect(self):
        from psycopg import sql
        from ruleledger.api.governance_database import INSERT, TABLES, UPDATE, check_governance_role
        from ruleledger.persistence.connections import disconnect_connection, disconnect_impact, set_paused
        request = self._live_with_a_published_rule()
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
            check_governance_role(self.db)
            set_paused(self.db, **self.who('owner'), request_id=request, paused=True)
            set_paused(self.db, **self.who('owner'), request_id=request, paused=False)
            impact = disconnect_impact(self.db, **self.who('owner'), request_id=request)
            disconnect_connection(self.db, **self.who('owner'), request_id=request, expected_rules=impact['rules'], reason='Moved to Teams')
            for forbidden in ("UPDATE connector_connections SET collection_id='x'",  # only the switch columns
                              "UPDATE connector_connections SET status='active'",  # a disconnect is final
                              "UPDATE connector_connections SET paused_at=now(),paused_by='owner'",
                              "UPDATE revision_access_grants SET revoked_at=NULL",  # a withdrawn grant cannot be restored
                              "UPDATE revision_access_grants SET expires_at=now()+interval '9 years'"):
                with self.subTest(sql=forbidden), self.assertRaises(Exception):
                    with self.db.transaction():
                        self.db.execute(forbidden)
        finally:
            self.db.execute('RESET ROLE')
            self.db.execute(sql.SQL('DROP OWNED BY {}').format(role))
            self.db.execute(sql.SQL('DROP ROLE {}').format(role))
        self.assertFalse(self._visible_to('ravi'))


if __name__ == '__main__':
    unittest.main()
