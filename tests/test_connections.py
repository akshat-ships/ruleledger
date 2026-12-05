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


if __name__ == '__main__':
    unittest.main()
