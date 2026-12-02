"""Teams channel, meeting transcript and shared-mailbox adapters (fake Graph, no network)."""

import json
import os
from pathlib import Path
import unittest
from uuid import uuid4

from ruleledger.ingestion.connector_contract import AccessRevoked, ConnectorRejected, ConnectorThrottled
from ruleledger.ingestion.microsoft_conversations import (MeetingTranscriptAdapter, SharedMailboxAdapter, TeamsChannelAdapter,
                                                          parse_collection)
from ruleledger.ingestion.microsoft_drive import CursorExpired, GraphError
from ruleledger.ingestion.microsoft_transport import HttpResult, ScopedGraphReader

TEAM, ORG, MBX = '11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222', '33333333-3333-4333-8333-333333333333'
CHANNEL = '19:apchannel01@thread.tacv2'
G = 'https://graph.microsoft.com/v1.0'
BASE = f'{G}/teams/{TEAM}/channels/{CHANNEL}/messages'


class FakeGraph:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def _get(self, url):
        self.calls.append(url)
        value = self.routes.get(url)
        if callable(value):
            value = value()
        if isinstance(value, GraphError):
            raise value
        if value is None:
            raise GraphError(404)
        return value

    def get_json(self, url, *, page_size=None):
        return self._get(url)

    def download(self, url, *, max_bytes, accept):
        return self._get(url)


class FakeAccess:
    identity_issuer = 'https://login.microsoftonline.com/x/v2.0'

    def __init__(self, subjects=('priya',)):
        self.result, self.urls = subjects, []

    def subjects(self, *, url, matches):
        self.urls.append(url)
        return self.result


def msg(i, text, reply_to=None, kind='message', **extra):
    m = {'id': i, 'messageType': kind, 'etag': '1', 'lastModifiedDateTime': '2026-04-20T09:00:00Z',
         'createdDateTime': f'2026-04-20T09:{int(i) % 60:02d}:00Z', 'from': {'user': {'displayName': 'Priya Nair', 'id': 'secret-object-id'}},
         'body': {'contentType': 'html', 'content': f'<p>{text}</p>'}, 'reactions': [{'reactionType': 'like'}], **extra}
    if reply_to:
        m['replyToId'] = reply_to
    return m


class TeamsChannelTests(unittest.TestCase):
    def routes(self):
        return {
            f'{BASE}/delta?$top=5': {'value': [{'id': '1'}, {'id': '2'}, {'id': '3', 'deletedDateTime': '2026-04-21T00:00:00Z'}, {'id': '1'}],
                                     '@odata.deltaLink': f'{BASE}/delta?$deltatoken=abc'},
            f'{BASE}/1': msg('1', 'Can we raise the Northwind tolerance to 2%?'),
            f'{BASE}/1/replies?$top=50': {'value': [msg('10', 'Approved, 2% from 1 May.', '1')], '@odata.nextLink': f'{BASE}/1/replies?$skiptoken=p2'},
            f'{BASE}/1/replies?$skiptoken=p2': {'value': [msg('11', 'Thanks!', '1'), msg('12', 'removed', '1', deletedDateTime='2026-04-21T00:00:00Z')]},
            f'{BASE}/2': msg('2', 'Member added', kind='systemEventMessage'),
        }

    def test_threads_become_chat_exports_with_replies(self):
        from ruleledger.domain.triage import units
        from ruleledger.ingestion.documents import parse_document
        graph, access = FakeGraph(self.routes()), FakeAccess()
        adapter = TeamsChannelAdapter(team_id=TEAM, channel=CHANNEL, reader=graph, access=access)
        page = adapter.fetch_page(None)
        self.assertEqual(page.next_cursor, f'{BASE}/delta?$deltatoken=abc')
        self.assertEqual([(r.resource_id, r.status) for r in page.resources], [('1', 'active'), ('3', 'deleted')])  # system post skipped, repeat ignored
        thread = page.resources[0]
        self.assertEqual((thread.media_type, thread.subjects), ('application/json', ('priya',)))
        exported = json.loads(thread.payload)['value']
        self.assertEqual([m['id'] for m in exported], ['1', '10', '11'])  # deleted reply dropped
        self.assertNotIn('secret-object-id', thread.payload.decode())  # only what the parser needs
        self.assertNotIn('reactions', thread.payload.decode())
        blocks = parse_document(thread.payload, 'application/json')
        self.assertEqual([u.context for u in units(blocks)][1], ('Priya Nair: Can we raise the Northwind tolerance to 2%?',))
        self.assertEqual(TeamsChannelAdapter(team_id=TEAM, channel=CHANNEL, reader=FakeGraph(self.routes()), access=access)
                         .fetch_page(None).resources[0].revision_id, thread.revision_id)  # deterministic revision

    def test_scope_and_failure_handling(self):
        routes = self.routes()
        adapter = TeamsChannelAdapter(team_id=TEAM, channel=CHANNEL, reader=FakeGraph(routes), access=FakeAccess())
        for outside in (f'{G}/teams/{TEAM}/channels/19:other@thread.tacv2/messages/delta?$deltatoken=x', 'https://evil.example/v1.0/x',
                        f'{BASE}/delta?$deltatoken=x#frag'):
            with self.assertRaises(ConnectorRejected):
                adapter.fetch_page(outside)
        routes[f'{BASE}/1/replies?$top=50'] = {'value': [], '@odata.nextLink': f'{G}/teams/{TEAM}/channels/{CHANNEL}/messages/9/replies?x=1'}
        with self.assertRaises(ConnectorRejected):
            adapter.refresh_resource('1')  # a replies continuation outside the thread
        routes[f'{BASE}/1/replies?$top=50'] = {'value': []}
        versions = iter([msg('1', 'a'), msg('1', 'a', etag='2')])
        routes[f'{BASE}/1'] = lambda: next(versions)
        with self.assertRaises(ConnectorRejected):
            adapter.refresh_resource('1')  # changed while reading
        routes[f'{BASE}/1'] = msg('1', 'a')
        self.assertEqual(TeamsChannelAdapter(team_id=TEAM, channel=CHANNEL, reader=FakeGraph(routes), access=FakeAccess(None))
                         .refresh_resource('1').status, 'access_revoked')  # no proof, no grant
        self.assertEqual(TeamsChannelAdapter(team_id=TEAM, channel=CHANNEL, reader=FakeGraph(routes), access=None)
                         .refresh_resource('1').status, 'access_revoked')
        for status, error in ((429, ConnectorThrottled), (403, AccessRevoked), (410, CursorExpired), (500, ConnectorRejected)):
            routes[f'{BASE}/delta?$top=5'] = GraphError(status)
            with self.subTest(status=status), self.assertRaises(error):
                adapter.fetch_page(None)
        self.assertEqual(adapter.refresh_resource('404').status, 'deleted')
        with self.assertRaises(ConnectorRejected):
            adapter.refresh_resource('1/../2')


class TranscriptAndMailTests(unittest.TestCase):
    def test_transcripts(self):
        users = f'{G}/users/{ORG}/onlineMeetings'
        first = f"{users}/getAllTranscripts(meetingOrganizerUserId='{ORG}')/delta"
        vtt = b'WEBVTT\n\n1\n00:13:00.000 --> 00:13:09.000\n<v Priya>From Monday, bank changes need a call-back.\n'
        routes = {first: {'value': [{'id': 'TR1=', 'meetingId': 'MTG1'}], '@odata.deltaLink': f'{users}/getAllTranscripts/delta?$deltatoken=z'},
                  f'{users}/MTG1/transcripts/TR1=': {'id': 'TR1=', 'meetingOrganizer': {'user': {'id': ORG}}},
                  f'{users}/MTG1/transcripts/TR1=/content?$format=text/vtt': vtt}
        adapter = MeetingTranscriptAdapter(organizer_id=ORG, reader=FakeGraph(routes), access=FakeAccess())
        page = adapter.fetch_page(None)
        snap = page.resources[0]
        self.assertEqual((snap.resource_id, snap.media_type, snap.payload), ('MTG1~TR1=', 'text/vtt', vtt))
        self.assertEqual(adapter.fetch_page(page.next_cursor if False else first).resources[0].revision_id, snap.revision_id)
        routes[f'{users}/MTG1/transcripts/TR1=']['meetingOrganizer']['user']['id'] = str(uuid4())
        with self.assertRaises(ConnectorRejected):
            adapter.refresh_resource('MTG1~TR1=')  # another organizer's meeting
        routes[f'{users}/MTG1/transcripts/TR1=']['meetingOrganizer']['user']['id'] = ORG
        routes[f'{users}/MTG1/transcripts/TR1=/content?$format=text/vtt'] = b'<html>login</html>'
        with self.assertRaises(ConnectorRejected):
            adapter.refresh_resource('MTG1~TR1=')
        with self.assertRaises(ConnectorRejected):
            adapter.fetch_page(f'{G}/users/{str(uuid4())}/onlineMeetings/getAllTranscripts/delta?$deltatoken=z')

    def test_mailbox_messages_keep_authentication_headers(self):
        from ruleledger.domain.triage import rule_label, units
        from ruleledger.ingestion.documents import parse_document
        base = f'{G}/users/{MBX}'
        mime = (b'From: "AP Controller" <controller@meridian-ap.example>\nSubject: Urgent bank change\n'
                b'Authentication-Results: mx.example.com; spf=fail; dkim=none; dmarc=fail\n\nApproved: change the account today.\n')
        meta = {'id': 'AAM1=', 'changeKey': 'CK1', 'parentFolderId': 'INBOX1'}
        routes = {f'{base}/mailFolders/INBOX1/messages/delta?$select=id,changeKey,parentFolderId':
                  {'value': [{'id': 'AAM1='}, {'id': 'AAM2=', '@removed': {'reason': 'deleted'}}], '@odata.deltaLink': f'{base}/mailFolders/INBOX1/messages/delta?$deltatoken=m'},
                  f'{base}/messages/AAM1=?$select=id,changeKey,parentFolderId': meta,
                  f'{base}/messages/AAM1=/$value': mime}
        adapter = SharedMailboxAdapter(mailbox_id=MBX, folder_id='INBOX1', reader=FakeGraph(routes), access=FakeAccess())
        page = adapter.fetch_page(None)
        self.assertEqual([(r.resource_id, r.status) for r in page.resources], [('AAM1=', 'active'), ('AAM2=', 'deleted')])
        blocks = parse_document(page.resources[0].payload, 'message/rfc822')
        self.assertEqual(rule_label(units(blocks)[0])[0], 'spoof')  # triage still sees the headers
        meta['parentFolderId'] = 'ARCHIVE'
        self.assertEqual(adapter.refresh_resource('AAM1=').status, 'deleted')  # moved out of the selected folder
        meta['parentFolderId'] = 'INBOX1'
        keys = iter(['CK1', 'CK2'])
        routes[f'{base}/messages/AAM1=?$select=id,changeKey,parentFolderId'] = lambda: dict(meta, changeKey=next(keys))
        with self.assertRaises(ConnectorRejected):
            adapter.refresh_resource('AAM1=')

    def test_collection_identifiers_round_trip_into_onboarding_alphabet(self):
        import re
        for adapter in (TeamsChannelAdapter(team_id=TEAM, channel=CHANNEL, reader=None),
                        MeetingTranscriptAdapter(organizer_id=ORG, reader=None),
                        SharedMailboxAdapter(mailbox_id=MBX, folder_id='AAMk+x==', reader=None)):
            self.assertTrue(re.fullmatch(r'[A-Za-z0-9_!.-]{1,512}', adapter.collection_id))
            self.assertEqual(type(adapter)(**parse_collection(adapter.provider, adapter.collection_id), reader=None).collection_id, adapter.collection_id)
        for bad in ('x!!19!zbad', 'no-separator', 'a!!b!!c'):
            with self.assertRaises(ConnectorRejected):
                TeamsChannelAdapter(**parse_collection('microsoft-teams-channel', bad), reader=None)


class ScopedReaderAndAccessTests(unittest.TestCase):
    def test_reader_is_confined_and_never_follows_redirects(self):
        seen = []

        def request(method, url, *, headers, body=None, max_bytes):
            seen.append((url, headers))
            return HttpResult(302, location='https://evil.example/x') if url.endswith('$value') else HttpResult(200, b'{"value":[]}')

        token = type('T', (), {'tenant_id': 't', 'token': lambda self: 'tok'})()
        reader = ScopedGraphReader(prefixes=(f'/v1.0/users/{MBX}/messages',), token_source=token, enabled=True, request=request)
        reader.get_json(f'{G}/users/{MBX}/messages/AAM1=', page_size=5)
        self.assertEqual(seen[0][1]['Prefer'], 'odata.maxpagesize=5')
        for url in (f'{G}/users/{MBX}/mailFolders/x/messages', f'{G}/users/{MBX}/messages/../../me', f'{G}/users/{MBX}/messages/%2e%2e/x',
                    f'https://graph.microsoft.com.evil.example/v1.0/users/{MBX}/messages/1', f'{G}/users/{MBX}/messagesX'):
            with self.subTest(url=url), self.assertRaises(ConnectorRejected):
                reader.get_json(url)
        with self.assertRaises(GraphError):
            reader.download(f'{G}/users/{MBX}/messages/AAM1=/$value', max_bytes=1000, accept='message/rfc822')
        self.assertEqual(len(seen), 2)  # the redirect target was never requested
        with self.assertRaises(ConnectorRejected):
            ScopedGraphReader(prefixes=('/v1.0/users',), token_source=token)  # disabled by default

    def test_delegated_and_organizer_access(self):
        from ruleledger.ingestion.microsoft_access import ApprovedEmployee, DelegatedConversationAccess, DelegatedCredential, OrganizerAccess
        tenant = str(uuid4())
        priya, ravi = ApprovedEmployee('priya', str(uuid4())), ApprovedEmployee('ravi', str(uuid4()))
        tokens = {'priya': 'tok-priya', 'ravi': 'tok-ravi'}

        class Broker:
            def credential(self, employee):
                return DelegatedCredential(tenant, employee.object_id, employee.subject, tokens[employee.subject])

        def request(method, url, *, headers, body=None, max_bytes):
            who = 'priya' if headers['Authorization'].endswith('priya') else 'ravi'
            if url.endswith('/me?$select=id'):
                return HttpResult(200, json.dumps({'id': (priya if who == 'priya' else ravi).object_id}).encode())
            return HttpResult(200, b'{"id":"1"}') if who == 'priya' else HttpResult(403)  # ravi is not in the channel

        pilot = dict(tenant_id=tenant, employees=(priya, ravi), broker=Broker(), enabled=True, request=request)
        prefixes = (f'/v1.0/teams/{TEAM}/channels/{CHANNEL}/messages',)
        access = DelegatedConversationAccess(prefixes=prefixes, **pilot)
        self.assertEqual(access.subjects(url=f'{BASE}/1', matches=lambda d: d.get('id') == '1'), ('priya',))
        self.assertEqual(access.subjects(url=f'{BASE}/1', matches=lambda d: False), ())
        self.assertEqual(OrganizerAccess(organizer_id=ravi.object_id, **pilot).subjects(url='x', matches=None), ('ravi',))
        tokens['ravi'] = 'bad token!'
        self.assertEqual(OrganizerAccess(organizer_id=ravi.object_id, **pilot).subjects(url='x', matches=None), ())


class FactoryTests(unittest.TestCase):
    def test_factory_builds_scoped_adapter_and_matching_access(self):
        from ruleledger.ingestion.microsoft_access import ApprovedEmployee, DelegatedConversationAccess, OrganizerAccess
        from ruleledger.ingestion.microsoft_runtime import conversation_adapter
        from ruleledger.persistence.microsoft_consent import Registration
        tenant = str(uuid4())
        token = type('T', (), {'tenant_id': tenant, 'token': lambda self: 'tok'})()
        employees = (ApprovedEmployee('priya', str(uuid4())),)
        cases = ((TeamsChannelAdapter(team_id=TEAM, channel=CHANNEL, reader=None), DelegatedConversationAccess),
                 (MeetingTranscriptAdapter(organizer_id=ORG, reader=None), OrganizerAccess),
                 (SharedMailboxAdapter(mailbox_id=MBX, folder_id='AAMk+x==', reader=None), DelegatedConversationAccess))
        for shape, access_type in cases:
            reg = Registration('a', 'ap', 'req', str(uuid4()), shape.collection_id, tenant, f'https://login.microsoftonline.com/{tenant}/v2.0')
            adapter = conversation_adapter(shape.provider, reg, token_source=token, employees=employees, broker=object(), request=lambda *a, **k: None)
            self.assertEqual((type(adapter), adapter.collection_id, type(adapter._access)), (type(shape), shape.collection_id, access_type))
            self.assertEqual(adapter.identity_issuer, reg.identity_issuer)
            with self.assertRaises(ConnectorRejected):  # the reader cannot leave the adapter's own paths
                adapter._reader.get_json(f'{G}/users/{str(uuid4())}/messages/1')
        with self.assertRaises(ConnectorRejected):
            conversation_adapter('microsoft-slack', reg, token_source=token, employees=employees, broker=object())


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class OnboardingProviderTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        self.db = psycopg.connect(os.environ['RULELEDGER_TEST_DATABASE_URL'], autocommit=True)
        self.schema = 'ruleledger_test_' + uuid4().hex
        self.addCleanup(self.db.close)
        self.db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.db.execute, sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        self.db.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(self.schema)))
        for migration in sorted((Path(__file__).resolve().parents[1] / 'backend/migrations').glob('*.sql')):
            self.db.execute(migration.read_text())
        self.db.execute("INSERT INTO organizations VALUES ('a','A')")
        self.db.execute("INSERT INTO workspaces VALUES ('a','ap','AP')")
        self.db.execute("INSERT INTO principals VALUES ('a','owner',true)")
        self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap','owner','owner',true)")
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://id.example','owner','owner',true)")

    def test_requests_record_provider_and_reject_non_canonical_collections(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.connector_onboarding import list_microsoft_requests, request_microsoft_collection, request_microsoft_drive
        owner = dict(organization_id='a', workspace_id='ap', identity=IdentityReference('https://id.example', 'owner'))
        channel = TeamsChannelAdapter(team_id=TEAM, channel=CHANNEL, reader=None).collection_id
        result = request_microsoft_collection(self.db, **owner, provider='microsoft-teams-channel', collection_id=channel, authorized=True)
        self.assertEqual(result['status'], 'awaiting_admin_validation')
        request_microsoft_drive(self.db, **owner, collection_id='b!drive', authorized=True)
        self.assertEqual({r['collection_id']: r['provider'] for r in list_microsoft_requests(self.db, **owner)},
                         {channel: 'microsoft-teams-channel', 'b!drive': 'microsoft-drive'})
        for provider, collection in (('microsoft-teams-channel', 'b!drive2'), ('microsoft-teams-transcripts', 'not-a-guid'),
                                     ('microsoft-mailbox', f'{MBX}!!folder!z'), ('microsoft-slack', 'x')):
            with self.subTest(provider=provider), self.assertRaises(ValueError):
                request_microsoft_collection(self.db, **owner, provider=provider, collection_id=collection, authorized=True)
        with self.assertRaises(ValueError):  # the same collection cannot be re-requested under another provider
            request_microsoft_collection(self.db, **owner, provider='microsoft-drive', collection_id=channel, authorized=True)


if __name__ == '__main__':
    unittest.main()
