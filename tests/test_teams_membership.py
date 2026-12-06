"""Teams channels by membership (M17): members are the audience, read with the Teams app's own token (fake Graph)."""

import json
import os
from pathlib import Path
import unittest
from uuid import uuid4

from ruleledger.ingestion.connector_contract import AccessRevoked, ConnectorRejected, ConnectorThrottled
from ruleledger.ingestion.microsoft_transport import HttpResult
from ruleledger.ingestion.teams_membership import TeamsChannelMembers, TeamsMembershipFactory, entra_issuer, membership_adapter

TENANT, OTHER = '44444444-4444-4444-8444-444444444444', '55555555-5555-4555-8555-555555555555'
TEAM = '11111111-1111-4111-8111-111111111111'
CHANNEL = '19:apchannel01@thread.tacv2'
COLLECTION = f'{TEAM}!!19!capchannel01!athread.tacv2'
G = 'https://graph.microsoft.com/v1.0'
CH = f'{G}/teams/{TEAM}/channels/{CHANNEL}'
PRIYA, RAVI, MEENA, GUEST = (str(uuid4()) for _ in range(4))


def member(user, tenant=TENANT, kind='#microsoft.graph.aadUserConversationMember'):
    return {'@odata.type': kind, 'userId': user, 'tenantId': tenant, 'displayName': 'x', 'email': 'x@example.com'}


def msg(i, text, reply_to=None):
    m = {'id': i, 'messageType': 'message', 'etag': '1', 'lastModifiedDateTime': '2026-04-20T09:00:00Z', 'createdDateTime': '2026-04-20T09:00:00Z',
         'from': {'user': {'displayName': 'Priya Nair', 'id': PRIYA}}, 'body': {'contentType': 'html', 'content': f'<p>{text}</p>'}}
    if reply_to:
        m['replyToId'] = reply_to
    return m


class Token:
    tenant_id = TENANT

    def token(self):
        return 'app-token'


class Graph:
    """Fake HTTPS for ScopedGraphReader: routes by URL, records calls."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, method, url, *, headers, body=None, max_bytes):
        self.calls.append(url)
        assert headers['Authorization'] == 'Bearer app-token'
        value = self.routes.get(url)
        if isinstance(value, int):
            return HttpResult(value, b'', retry_after=7 if value == 429 else None)
        if value is None:
            return HttpResult(404)
        return HttpResult(200, json.dumps(value).encode())


def routes(**extra):
    return {
        CH: {'id': CHANNEL, 'membershipType': 'standard'},
        f'{CH}/members': {'value': [member(PRIYA), member(RAVI), member(GUEST, tenant=OTHER),
                                    {'@odata.type': '#microsoft.graph.skypeUserConversationMember', 'userId': MEENA}],
                          '@odata.nextLink': f'{CH}/members?$skiptoken=2'},
        f'{CH}/members?$skiptoken=2': {'value': [member(MEENA), member('not-a-guid')]},
        f'{CH}/messages/delta?$top=5': {'value': [{'id': '1'}], '@odata.deltaLink': f'{CH}/messages/delta?$deltatoken=abc'},
        f'{CH}/messages/1': msg('1', 'From 1 May, Northwind invoices over 5 lakh need the CFO.'),
        f'{CH}/messages/1/replies?$top=50': {'value': [msg('10', 'Agreed.', '1')]},
        **extra,
    }


class MembershipTests(unittest.TestCase):
    def access(self, graph, clock=lambda: 0.0):
        return TeamsChannelMembers(tenant_id=TENANT, team_id=TEAM, channel=CHANNEL, token_source=Token(), enabled=True, request=graph, clock=clock)

    def test_members_of_this_tenant_across_pages(self):
        self.assertEqual(self.access(Graph(routes())).members(), tuple(sorted((PRIYA, RAVI, MEENA))))  # guest and non-user skipped

    def test_membership_is_reused_for_a_few_minutes_then_reread(self):
        now = [0.0]
        graph = Graph(routes())
        access = self.access(graph, clock=lambda: now[0])
        access.members(), access.members()
        self.assertEqual(sum(u == f'{CH}/members' for u in graph.calls), 1)
        now[0] = 301
        access.members()
        self.assertEqual(sum(u == f'{CH}/members' for u in graph.calls), 2)

    def test_lost_access_throttling_and_escapes(self):
        with self.assertRaises(AccessRevoked):
            self.access(Graph(routes(**{f'{CH}/members': 403}))).members()  # app removed from the team
        with self.assertRaises(ConnectorThrottled):
            self.access(Graph(routes(**{f'{CH}/members': 429}))).members()
        escape = routes(**{f'{CH}/members': {'value': [member(PRIYA)], '@odata.nextLink': f'{G}/teams/{TEAM}/channels/19:other@thread.tacv2/members'}})
        with self.assertRaises(ConnectorRejected):
            self.access(Graph(escape)).members()
        self.assertIsNone(self.access(Graph(routes(**{f'{CH}/members': {'value': []}}))).subjects(url='u', matches=None))

    def test_wrong_tenant_token_is_refused(self):
        class Elsewhere(Token):
            tenant_id = OTHER
        with self.assertRaises(ConnectorRejected):
            TeamsChannelMembers(tenant_id=TENANT, team_id=TEAM, channel=CHANNEL, token_source=Elsewhere(), enabled=True)

    def test_threads_are_granted_to_every_member(self):
        adapter = membership_adapter(COLLECTION, tenant_id=TENANT, token_source=Token(), request=Graph(routes()))
        self.assertEqual(adapter.identity_issuer, entra_issuer(TENANT))
        page = adapter.fetch_page(None)
        (thread,) = page.resources
        self.assertEqual((thread.status, thread.subjects), ('active', tuple(sorted((PRIYA, RAVI, MEENA)))))
        self.assertIn('5 lakh', thread.payload.decode())


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class MembershipDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.persistence.connections import request_connection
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
        issuer = entra_issuer(TENANT)
        for principal, role, subject in (('owner', 'owner', str(uuid4())), ('admin', 'owner', str(uuid4())),
                                         ('priya', 'employee', PRIYA), ('ravi', 'employee', RAVI)):
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a',%s,%s,%s,true)", (issuer, subject, principal))
        self.owner = dict(organization_id='a', workspace_id='ap', identity=IdentityReference(issuer, self.db.execute(
            "SELECT subject FROM identity_bindings WHERE principal_id='owner'").fetchone()[0]))
        self.request = request_connection(self.db, **self.owner, provider='microsoft-teams-channel', label='AP floor',
                                          collection_id=COLLECTION, authorized=True)['request_id']
        self.db.execute("INSERT INTO connector_admin_reviews (organization_id,workspace_id,request_id,reviewed_by,approved) VALUES ('a','ap',%s,'admin',true)",
                        (self.request,))

    def activate(self, graph):
        from ruleledger.persistence.teams_activation import activate_teams_channel
        from ruleledger.persistence import teams_activation
        from unittest.mock import patch
        real = teams_activation.membership_adapter
        with patch.object(teams_activation, 'membership_adapter', lambda c, **kw: real(c, **kw, request=graph)):
            return activate_teams_channel(self.db, organization_id='a', workspace_id='ap', request_id=self.request,
                                          tenant_id=TENANT, token_source=Token())

    def test_activate_then_sync_grants_channel_members_who_are_ruleledger_people(self):
        from contextlib import nullcontext
        from ruleledger.persistence.connector_scheduler import tick
        graph = Graph(routes())
        result = self.activate(graph)
        self.assertEqual((result['channel_kind'], result['members']), ('standard', 3))
        self.assertEqual(self.activate(graph)['connection_id'], result['connection_id'])  # idempotent
        row = self.db.execute('SELECT tenant_id::text,broker_registration_id FROM connector_activations').fetchone()
        self.assertEqual(row, (TENANT, None))
        factory = TeamsMembershipFactory(organization_id='a', connection_factory=lambda: nullcontext(self.db),
                                         app_token_for_tenant=lambda tenant: Token(), enabled=True, request=graph)
        self.db.execute("UPDATE connector_schedules SET next_refresh_at=now()+interval '1 hour'")  # the first task is the sync
        self.assertTrue(tick(self.db, 'a', adapter_factory=factory))
        grants = {r[0] for r in self.db.execute('SELECT principal_id FROM revision_access_grants WHERE revoked_at IS NULL')}
        self.assertEqual(grants, {'priya', 'ravi'})  # Meena is a channel member but not a Ruleledger person; the owner is not in the channel
        status = self.db.execute("SELECT status,last_error FROM connector_connections c JOIN connector_schedules s ON s.connection_id=c.id").fetchone()
        self.assertEqual(status, ('active', None))
        # Ravi leaves the channel: the next access refresh withdraws his grant; Priya keeps hers.
        graph.routes[f'{CH}/members'] = {'value': [member(PRIYA)]}
        self.db.execute("UPDATE connector_resources SET observed_at=now()-interval '10 minutes'")
        self.db.execute("UPDATE connector_schedules SET next_refresh_at=now()-interval '1 minute',next_sync_at=now()+interval '1 hour'")
        self.assertTrue(tick(self.db, 'a', adapter_factory=factory))
        grants = {r[0] for r in self.db.execute('SELECT principal_id FROM revision_access_grants WHERE revoked_at IS NULL')}
        self.assertEqual(grants, {'priya'})

    def test_shared_channels_and_missing_consent_are_refused(self):
        from ruleledger.ingestion.connector_contract import ConnectorRejected
        with self.assertRaisesRegex(ConnectorRejected, 'Shared channels'):
            self.activate(Graph(routes(**{CH: {'id': CHANNEL, 'membershipType': 'shared'}})))
        with self.assertRaisesRegex(ConnectorRejected, 'cannot see this channel'):
            self.activate(Graph(routes(**{CH: 403})))
        with self.assertRaises(Exception):
            self.activate(Graph(routes(**{f'{CH}/messages/delta?$top=5': 403})))  # members readable, messages not: no RSC for messages
        self.assertEqual(self.db.execute('SELECT count(*) FROM connector_connections').fetchone()[0], 0)

    def test_other_microsoft_collections_still_need_a_consent_broker(self):
        import psycopg
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.db.execute("""INSERT INTO connector_activations (organization_id,workspace_id,request_id,connection_id,provider,collection_id,tenant_id,verified_at)
                VALUES ('a','ap',%s,'c','microsoft-mailbox','x',%s,now())""", (self.request, TENANT))

    def test_admin_command(self):
        import io
        from contextlib import nullcontext, redirect_stderr, redirect_stdout
        from unittest.mock import patch
        from ruleledger import admin
        env = {'RULELEDGER_ADMIN_DATABASE_URL': 'postgresql://x', 'RULELEDGER_ORGANIZATION_ID': 'a', 'RULELEDGER_TEAMS_TENANT_ID': TENANT,
               'RULELEDGER_TEAMS_BOT_APP_ID': str(uuid4()), 'RULELEDGER_TEAMS_APP_SECRET': 's3cret-value'}
        argv = ['activate-teams-channel', '--workspace', 'ap', '--request', self.request]
        out, err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, env), patch('psycopg.connect', lambda *a, **k: nullcontext(self.db)), \
                patch('ruleledger.persistence.teams_activation.activate_teams_channel',
                      return_value={'connection_id': 'c1', 'channel_kind': 'standard', 'members': 12}) as called, redirect_stdout(out):
            self.assertEqual(admin.main(argv), 0)
        self.assertIn('12 members in your organization', out.getvalue())
        self.assertEqual(called.call_args.kwargs['tenant_id'], TENANT)
        with patch.dict(os.environ, {**env, 'RULELEDGER_TEAMS_APP_SECRET': ''}), patch('psycopg.connect', lambda *a, **k: nullcontext(self.db)), \
                redirect_stderr(err), redirect_stdout(out):
            self.assertNotEqual(admin.main(argv), 0)  # no secret: refused, nothing activated
        self.assertNotIn('s3cret', err.getvalue() + out.getvalue())
        self.assertEqual(self.db.execute('SELECT count(*) FROM connector_connections').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
