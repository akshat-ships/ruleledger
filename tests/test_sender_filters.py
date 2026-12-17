"""Sender filters for mailbox connections (M41, ADR-115): mail from other senders is never downloaded."""

import importlib.util
import os
from pathlib import Path
import unittest
from uuid import uuid4

from ruleledger.domain.sender_domains import SenderDomainsInvalid, allowed, domain_of, normalize
from ruleledger.ingestion.microsoft_conversations import SharedMailboxAdapter

import test_google_workspace as gw
from test_microsoft_conversations import MBX, FakeAccess, FakeGraph, G

MIME = b'From: rohan@northwind.example\nSubject: New tolerance\nAuthentication-Results: mx.example.com; dmarc=pass\n\nFrom 1 Jan the tolerance is 3%.\n'


class DomainRuleTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize([' @Northwind.Example ', 'northwind.example', 'b.example.']), ('b.example', 'northwind.example'))
        self.assertEqual(normalize(None), ())
        self.assertEqual(normalize([]), ())
        for bad in (['not a domain'], ['localhost'], 'client.com', [f'd{i}.example' for i in range(51)]):
            with self.subTest(bad=bad), self.assertRaises(SenderDomainsInvalid):
                normalize(bad)

    def test_allowed_includes_subdomains_only(self):
        listed = ('northwind.example',)
        self.assertTrue(allowed('northwind.example', listed))
        self.assertTrue(allowed('ap.northwind.example', listed))
        self.assertFalse(allowed('evilnorthwind.example', listed))  # not a subdomain
        self.assertFalse(allowed('northwind.example.evil.example', listed))
        self.assertFalse(allowed(None, listed))
        self.assertTrue(allowed(None, ()))  # no filter: every sender

    def test_domain_of_a_from_header(self):
        self.assertEqual(domain_of('"Rohan" <Rohan@AP.Northwind.Example>'), 'ap.northwind.example')
        self.assertEqual(domain_of('rohan@northwind.example'), 'northwind.example')
        for bad in ('a@x.example, b@y.example', 'no address', '', None, 'a@b@c.example'):
            with self.subTest(bad=bad):
                self.assertIsNone(domain_of(bad))


class MailboxFilterTests(unittest.TestCase):
    def routes(self, sender):
        base = f'{G}/users/{MBX}'
        return base, {f'{base}/mailFolders/INBOX1/messages/delta?$select=id,changeKey,parentFolderId':
                      {'value': [{'id': 'AAM1='}], '@odata.deltaLink': f'{base}/mailFolders/INBOX1/messages/delta?$deltatoken=m'},
                      f'{base}/messages/AAM1=?$select=id,changeKey,parentFolderId': {'id': 'AAM1=', 'changeKey': 'CK1', 'parentFolderId': 'INBOX1'},
                      f'{base}/messages/AAM1=?$select=id,from': {'id': 'AAM1=', 'from': {'emailAddress': {'name': 'Rohan', 'address': sender}}},
                      f'{base}/messages/AAM1=/$value': MIME}

    def test_listed_sender_is_read(self):
        base, routes = self.routes('rohan@ap.northwind.example')
        adapter = SharedMailboxAdapter(mailbox_id=MBX, folder_id='INBOX1', reader=(graph := FakeGraph(routes)), access=FakeAccess(),
                                       sender_domains=['northwind.example'])
        (item,) = adapter.fetch_page(None).resources
        self.assertEqual(item.status, 'active')
        self.assertIn(f'{base}/messages/AAM1=/$value', graph.calls)

    def test_other_senders_are_never_downloaded(self):
        base, routes = self.routes('someone@unrelated.example')
        adapter = SharedMailboxAdapter(mailbox_id=MBX, folder_id='INBOX1', reader=(graph := FakeGraph(routes)), access=FakeAccess(),
                                       sender_domains=['northwind.example'])
        (item,) = adapter.fetch_page(None).resources
        self.assertEqual((item.status, item.payload), ('deleted', None))
        self.assertNotIn(f'{base}/messages/AAM1=/$value', graph.calls)
        self.assertEqual(adapter.refresh_resource('AAM1=').status, 'deleted')  # a narrowed filter retires what was read

    def test_without_a_filter_nothing_changes(self):
        base, routes = self.routes('someone@unrelated.example')
        adapter = SharedMailboxAdapter(mailbox_id=MBX, folder_id='INBOX1', reader=(graph := FakeGraph(routes)), access=FakeAccess())
        self.assertEqual(adapter.fetch_page(None).resources[0].status, 'active')
        self.assertNotIn(f'{base}/messages/AAM1=?$select=id,from', graph.calls)  # no extra call

    def test_a_missing_or_doubled_sender_is_not_listed(self):
        for sender in ('', 'not-an-address', 'a@northwind.example, b@northwind.example'):
            with self.subTest(sender=sender):
                _, routes = self.routes(sender)
                adapter = SharedMailboxAdapter(mailbox_id=MBX, folder_id='INBOX1', reader=FakeGraph(routes), access=FakeAccess(),
                                               sender_domains=['northwind.example'])
                self.assertEqual(adapter.fetch_page(None).resources[0].status, 'deleted')


class SenderGoogle(gw.Google):
    def __init__(self, sender, **overrides):
        super().__init__(**overrides)
        self.sender = sender

    def route(self, host, path, q, grant):
        if host == 'gmail.googleapis.com' and path == f'/gmail/v1/users/me/messages/{gw.MSG}' and q.get('format') == 'metadata':
            assert q.get('metadataHeaders') == 'From'
            return {'id': gw.MSG, 'labelIds': ['INBOX', 'Label_7'], 'payload': {'headers': [{'name': 'From', 'value': self.sender}]}}
        return super().route(host, path, q, grant)


@gw.NEEDS
class GmailFilterTests(unittest.TestCase):
    def adapter(self, google, domains):
        return gw.google_adapter('gmail-label', gw.gmail_collection(f'ap-changes@{gw.DOMAIN}', 'Label_7'), key_info=gw.KEY,
                                 admin_subject=gw.ADMIN, group=gw.GROUP, request=google, sender_domains=domains)

    def raw_reads(self, google):
        return [c for c in google.calls if c[2].endswith(f'/messages/{gw.MSG}') and c[3].get('format') == 'raw']

    def test_listed_sender_is_read(self):
        google = SenderGoogle('Rohan <rohan@northwind.example>')
        (message,) = self.adapter(google, ['northwind.example']).fetch_page(None).resources
        self.assertEqual(message.status, 'active')
        self.assertEqual(len(self.raw_reads(google)), 1)

    def test_other_senders_are_never_downloaded(self):
        google = SenderGoogle('Someone <someone@unrelated.example>')
        (message,) = self.adapter(google, ['northwind.example']).fetch_page(None).resources
        self.assertEqual(message.status, 'deleted')
        self.assertEqual(self.raw_reads(google), [])

    def test_without_a_filter_only_the_raw_message_is_read(self):
        google = SenderGoogle('Someone <someone@unrelated.example>')
        (message,) = self.adapter(google, ()).fetch_page(None).resources
        self.assertEqual(message.status, 'active')
        self.assertFalse([c for c in google.calls if c[3].get('format') == 'metadata'])


@unittest.skipUnless(importlib.util.find_spec('fastapi') and importlib.util.find_spec('jwt'), 'API dependencies not installed')
class RequestModelTests(unittest.TestCase):
    def test_google_kinds_and_sender_domains_are_accepted(self):
        from ruleledger.api import governance
        model = governance.ConnectionRequest
        body = model(provider='gmail-label', label='Client mail', collection_id='x', authorized=True, sender_domains=['northwind.example'])
        self.assertEqual(body.sender_domains, ['northwind.example'])
        self.assertEqual(model(provider='google-drive', label='Policies', link='https://drive.google.com/x', authorized=True).sender_domains, [])


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class SenderFilterDatabaseTests(unittest.TestCase):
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
        self.mailbox = SharedMailboxAdapter(mailbox_id=MBX, folder_id='INBOX1', reader=None).collection_id

    def request(self, **extra):
        from ruleledger.persistence.connections import request_connection
        return request_connection(self.db, **self.who('owner'), provider='microsoft-mailbox', label='Client mail',
                                  collection_id=self.mailbox, authorized=True, **extra)['request_id']

    def test_the_filter_is_stored_with_the_request(self):
        from ruleledger.persistence.connections import list_connections
        request = self.request(sender_domains=['Northwind.example', '@b.example'])
        (row,) = list_connections(self.db, **self.who('owner'))
        self.assertEqual((row['request_id'], row['sender_domains']), (request, ['b.example', 'northwind.example']))
        self.assertEqual(self.request(sender_domains=['other.example']), request)  # a repeated request keeps the filter
        self.assertEqual(list_connections(self.db, **self.who('owner'))[0]['sender_domains'], ['b.example', 'northwind.example'])

    def test_the_approving_administrator_sees_the_filter(self):
        from ruleledger.persistence.connector_onboarding import list_admin_reviews
        self.request(sender_domains=['northwind.example'])
        admin = dict(self.who('admin'), admin_subjects=frozenset({'admin'}), admin_issuer='https://id.example')
        (item,) = list_admin_reviews(self.db, **admin)['requests']
        self.assertEqual(item['sender_domains'], ['northwind.example'])
        from ruleledger.persistence.connections import request_connection
        request_connection(self.db, **self.who('owner'), provider='slack-channel', label='Floor', authorized=True,
                           link='https://app.slack.com/client/T0RULES1/C0APFLOOR')
        self.assertEqual(sorted(str(r['sender_domains']) for r in list_admin_reviews(self.db, **admin)['requests']), ["None", "['northwind.example']"])

    def test_only_mailboxes_take_a_filter_and_bad_domains_file_nothing(self):
        from ruleledger.persistence.connections import TargetInvalid, request_connection
        with self.assertRaises(TargetInvalid):
            request_connection(self.db, **self.who('owner'), provider='slack-channel', label='x', authorized=True,
                               link='https://app.slack.com/client/T0RULES1/C0APFLOOR', sender_domains=['northwind.example'])
        with self.assertRaises(TargetInvalid):
            self.request(sender_domains=['not a domain'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM connector_onboarding_requests').fetchone()[0], 0)

    def test_owners_change_it_audited_and_a_live_connection_rechecks_now(self):
        from ruleledger.persistence.connections import ConnectionUnavailable, TargetInvalid, list_connections, set_sender_domains
        from ruleledger.persistence.publication import PublicationRejected
        request = self.request()
        self.assertEqual(list_connections(self.db, **self.who('owner'))[0]['sender_domains'], [])
        self.db.execute("""INSERT INTO connector_connections (organization_id,id,workspace_id,provider,collection_id,identity_issuer,approved_by)
            VALUES ('a','conn1','ap','microsoft-mailbox',%s,'https://login.microsoftonline.com/t/v2.0','owner')""", (self.mailbox,))
        self.db.execute("""INSERT INTO connector_schedules (organization_id,connection_id,next_sync_at,next_refresh_at)
            VALUES ('a','conn1',now()+interval '1 hour',now()+interval '1 day')""")
        self.db.execute('SET session_replication_role = replica')  # skip the activation's links to a group registration; not under test here
        try:
            self.db.execute("""INSERT INTO connector_activations (organization_id,workspace_id,request_id,connection_id,provider,collection_id,
                tenant_id,readers_group_id,readers_group_name,verified_at)
                VALUES ('a','ap',%s,'conn1','microsoft-mailbox',%s,%s,%s,'AP Team',now())""", (request, self.mailbox, str(uuid4()), str(uuid4())))
        finally:
            self.db.execute('SET session_replication_role = DEFAULT')
        result = set_sender_domains(self.db, **self.who('owner'), request_id=request, domains=['northwind.example'])
        self.assertEqual(result, dict(request_id=request, sender_domains=['northwind.example'], changed=True))
        self.assertFalse(set_sender_domains(self.db, **self.who('owner'), request_id=request, domains=['NORTHWIND.example'])['changed'])
        due = self.db.execute("SELECT next_sync_at<=now() AND next_refresh_at<=now() FROM connector_schedules WHERE connection_id='conn1'").fetchone()[0]
        self.assertTrue(due)
        (details,) = self.db.execute("SELECT details FROM governance_audit WHERE action='connection_senders_set'").fetchone()
        self.assertEqual(details, {'before': [], 'after': ['northwind.example']})
        set_sender_domains(self.db, **self.who('owner'), request_id=request, domains=[])  # back to every sender
        self.assertEqual(list_connections(self.db, **self.who('owner'))[0]['sender_domains'], [])
        with self.assertRaises(PublicationRejected):
            set_sender_domains(self.db, **self.who('ravi'), request_id=request, domains=['x.example'])
        with self.assertRaises(ConnectionUnavailable):
            set_sender_domains(self.db, **self.who('owner'), request_id='nope', domains=['x.example'])
        with self.assertRaises(TargetInvalid):
            set_sender_domains(self.db, **self.who('owner'), request_id=request, domains=['nope'])

    def test_the_least_privilege_governance_role_can_set_but_never_delete(self):
        from psycopg import sql
        from ruleledger.api.governance_database import INSERT, TABLES, UPDATE, check_governance_role
        from ruleledger.persistence.connections import set_sender_domains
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
            request = self.request(sender_domains=['northwind.example'])
            set_sender_domains(self.db, **self.who('owner'), request_id=request, domains=['b.example'])
            for forbidden in ('DELETE FROM connection_sender_filters', "UPDATE connection_sender_filters SET request_id='x'",
                              "UPDATE connection_sender_filters SET organization_id='b'"):
                with self.subTest(sql=forbidden), self.assertRaises(Exception):
                    with self.db.transaction():
                        self.db.execute(forbidden)
        finally:
            self.db.execute('RESET ROLE')
            self.db.execute(sql.SQL('DROP OWNED BY {}').format(role))
            self.db.execute(sql.SQL('DROP ROLE {}').format(role))

    def test_runtime_query_reads_the_filter(self):
        """The Google factory's own query returns the filter for an activated Gmail label."""
        from ruleledger.ingestion.google_workspace import gmail_collection
        from ruleledger.persistence.connections import request_connection
        collection = gmail_collection('ap-changes@contoso.example', 'Label_7')
        request = request_connection(self.db, **self.who('owner'), provider='gmail-label', label='Client mail', collection_id=collection,
                                     authorized=True, sender_domains=['northwind.example'])['request_id']
        self.db.execute("""INSERT INTO connector_connections (organization_id,id,workspace_id,provider,collection_id,identity_issuer,approved_by)
            VALUES ('a','conn2','ap','gmail-label',%s,'https://accounts.google.com','owner')""", (collection,))
        self.db.execute('SET session_replication_role = replica')
        try:
            self.db.execute("""INSERT INTO connector_activations (organization_id,workspace_id,request_id,connection_id,provider,collection_id,
                google_domain,readers_group_email,readers_group_name,verified_at) VALUES ('a','ap',%s,'conn2','gmail-label',%s,'contoso.example',
                'ap-team@contoso.example','AP Team',now())""", (request, collection))
        finally:
            self.db.execute('SET session_replication_role = DEFAULT')
        seen = {}

        def fake_adapter(provider, collection_id, **kw):
            seen.update(kw)
            return 'adapter'
        import ruleledger.persistence.google_activation as ga
        original = ga.google_adapter
        ga.google_adapter = fake_adapter
        try:
            factory = ga.GoogleAccessFactory.__new__(ga.GoogleAccessFactory)
            factory._org, factory._connect, factory._key, factory._request = 'a', lambda: _Borrowed(self.db), lambda: {}, None
            factory._admin, factory._domain = 'it-admin@contoso.example', 'contoso.example'
            self.assertEqual(factory('a', 'conn2'), 'adapter')
        finally:
            ga.google_adapter = original
        self.assertEqual(seen['sender_domains'], ('northwind.example',))


class _Borrowed:
    """The test's connection as a context manager that does not close it."""

    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, *exc):
        return False


if __name__ == '__main__':
    unittest.main()
