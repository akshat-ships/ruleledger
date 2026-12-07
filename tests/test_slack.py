"""Slack channels (M13): threads as chat transcripts, channel members as access, signed events as fetch signals.

A fake Slack Web API only; nothing contacts slack.com.
"""

import hashlib
import hmac
import importlib.util
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

TEAM, CHANNEL = 'T0RULES1', 'C0APFLOOR'
ROOT, REPLY, OTHER = '1733400000.000100', '1733400060.000200', '1733403600.000300'
SECRET = 'a' * 32


class FakeSlack:
    """conversations.history/replies/members/info, users.info and auth.test over an in-memory channel."""

    def __init__(self):
        self.calls = []
        self.threads = {
            ROOT: [dict(ts=ROOT, user='U01PRIYA', text='Northwind price tolerance 3% from Monday <@U02RAVI>', thread_ts=ROOT, reply_count=1),
                   dict(ts=REPLY, user='U02RAVI', text='ok, line value only &amp; noted', thread_ts=ROOT)],
            OTHER: [dict(ts=OTHER, user='U02RAVI', text='Lunch? <https://menu.example|menu>')],
        }
        self.members = ['U01PRIYA', 'U02RAVI', 'U03GUEST']
        self.errors = {}
        self.status = {}
        self.files = {}
        self.downloads = {}

    def request(self, method, url, *, headers, body=None, max_bytes):
        from ruleledger.ingestion.microsoft_transport import HttpResult
        parts = urlsplit(url)
        assert parts.scheme == 'https' and parts.netloc in ('slack.com', 'files.slack.com'), url
        if parts.netloc == 'files.slack.com':
            self.calls.append(('download', parts.path, headers.get('Authorization')))
            return HttpResult(*self.downloads.get(parts.path, (404, b'')))
        name = parts.path.rsplit('/', 1)[-1]
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.calls.append((name, q, headers.get('Authorization')))
        if name in self.status:
            return HttpResult(self.status[name], b'', retry_after=7)
        if name in self.errors:
            return HttpResult(200, json.dumps({'ok': False, 'error': self.errors[name]}).encode())
        data = {'ok': True}
        if name == 'conversations.history':
            roots = sorted((m[0] for m in self.threads.values()), key=lambda m: m['ts'], reverse=True)
            if 'oldest' in q:
                roots = [m for m in roots if float(m['ts']) > float(q['oldest'])]
            data['messages'] = roots
        elif name == 'conversations.replies':
            if q['ts'] not in self.threads:
                data = {'ok': False, 'error': 'thread_not_found'}
            else:
                data['messages'] = self.threads[q['ts']]
        elif name == 'conversations.members':
            data['members'] = self.members
        elif name == 'conversations.info':
            data['channel'] = {'id': CHANNEL, 'is_private': False, 'is_archived': False}
        elif name == 'users.info':
            data['user'] = {'profile': {'real_name': {'U01PRIYA': 'Priya Nair', 'U02RAVI': 'Ravi Kumar'}.get(q['user'], q['user'])}}
        elif name == 'auth.test':
            data['team_id'] = TEAM
        elif name == 'files.info':
            if q['file'] not in self.files:
                data = {'ok': False, 'error': 'file_not_found'}
            else:
                data['file'] = self.files[q['file']]
        return HttpResult(200, json.dumps(data).encode())


def adapter(fake=None, token='xoxb-test-token'):
    from ruleledger.ingestion.slack import SlackChannelAdapter, SlackClient
    fake = fake or FakeSlack()
    return SlackChannelAdapter(team=TEAM, channel=CHANNEL, client=SlackClient(token_provider=lambda: token, request=fake.request, enabled=True)), fake


class AdapterTests(unittest.TestCase):
    def test_threads_become_transcripts_with_names_and_channel_members(self):
        a, fake = adapter()
        page = a.fetch_page(None)
        self.assertEqual(page.next_cursor, f'ts:{OTHER}')
        thread = next(r for r in page.resources if r.resource_id == ROOT)
        self.assertEqual((thread.status, thread.media_type, thread.subjects), ('active', 'application/json', ('U01PRIYA', 'U02RAVI', 'U03GUEST')))
        messages = json.loads(thread.payload)['messages']
        self.assertEqual([(m['author'], m['text']) for m in messages],
                         [('Priya Nair', 'Northwind price tolerance 3% from Monday @Ravi Kumar'), ('Ravi Kumar', 'ok, line value only & noted')])
        self.assertEqual(messages[1]['replyToId'], ROOT)
        lunch = json.loads(next(r for r in page.resources if r.resource_id == OTHER).payload)['messages'][0]
        self.assertEqual(lunch['text'], 'Lunch? menu (https://menu.example)')
        self.assertTrue(all(auth == 'Bearer xoxb-test-token' for _, _, auth in fake.calls))
        again = a.fetch_page(page.next_cursor)  # nothing newer
        self.assertEqual((again.resources, again.next_cursor), ((), f'ts:{OTHER}'))
        self.assertEqual(fake.calls[-1][1]['oldest'], OTHER)

    def test_shared_files_are_read_while_shared_here(self):
        a, fake = adapter()
        pdf = b'%PDF-1.4 synthetic SOP'
        fake.threads[ROOT][0]['files'] = [{'id': 'F0SOP', 'name': 'AP SOP v4.pdf'}]
        fake.threads[ROOT][1]['files'] = [{'id': 'F0ZIP', 'name': 'bundle.zip'}]  # files in replies count too
        fake.files = {'F0SOP': dict(id='F0SOP', mimetype='application/pdf', size=len(pdf), shares={'public': {CHANNEL: [{}]}},
                                    url_private_download='https://files.slack.com/files-pri/T0RULES1-F0SOP/download/ap-sop.pdf'),
                      'F0ZIP': dict(id='F0ZIP', mimetype='application/zip', size=10, shares={'public': {CHANNEL: [{}]}},
                                    url_private_download='https://files.slack.com/files-pri/T0RULES1-F0ZIP/download/bundle.zip')}
        fake.downloads = {'/files-pri/T0RULES1-F0SOP/download/ap-sop.pdf': (200, pdf)}
        page = a.fetch_page(None)
        sop, zipped = (r for r in page.resources if r.resource_id.startswith('file:'))
        self.assertEqual((sop.resource_id, sop.status, sop.media_type, sop.payload, sop.subjects),
                         ('file:F0SOP', 'active', 'application/pdf', pdf, ('U01PRIYA', 'U02RAVI', 'U03GUEST')))
        self.assertEqual(zipped.status, 'deleted')  # not a type the parsers read; never downloaded
        self.assertNotIn(('download', '/files-pri/T0RULES1-F0ZIP/download/bundle.zip', 'Bearer xoxb-test-token'), fake.calls)
        thread = json.loads(next(r for r in page.resources if r.resource_id == ROOT).payload)['messages'][0]
        self.assertIn('[shared file: AP SOP v4.pdf]', thread['text'])
        fake.files['F0SOP']['shares'] = {'public': {'C0ELSEWHERE': [{}]}}
        self.assertEqual(a.refresh_resource('file:F0SOP').status, 'deleted')  # unshared from this channel
        del fake.files['F0SOP']
        self.assertEqual(a.refresh_resource('file:F0SOP').status, 'deleted')
        fake.files['F0SOP'] = dict(id='F0SOP', mimetype='application/pdf', size=10, channels=[CHANNEL],
                                   url_private_download='https://evil.example/files-pri/x')
        from ruleledger.ingestion.connector_contract import ConnectorRejected
        with self.assertRaises(ConnectorRejected):
            a.refresh_resource('file:F0SOP')  # never downloads outside files.slack.com

    def test_the_transcript_reads_like_any_chat_export(self):
        from ruleledger.ingestion.communications import parse_chat_json
        a, _ = adapter()
        payload = a.refresh_resource(ROOT).payload
        turns = []
        class Out:
            def add(self, kind, locator, text):
                turns.append((kind, locator, text))
        parse_chat_json(payload, Out())
        self.assertEqual(turns[0], ('turn', f'message:{ROOT}@2024-12-05T12:00:00Z', 'Priya Nair: Northwind price tolerance 3% from Monday @Ravi Kumar'))
        self.assertTrue(turns[1][1].endswith(f':reply-to:{ROOT}'))

    def test_deleted_revoked_and_throttled(self):
        from ruleledger.ingestion.connector_contract import AccessRevoked, ConnectorThrottled
        a, fake = adapter()
        self.assertEqual(a.refresh_resource('1733499999.000000').status, 'deleted')
        fake.errors['conversations.replies'] = 'not_in_channel'
        self.assertEqual(a.refresh_resource(ROOT).status, 'access_revoked')
        fake.errors = {'conversations.history': 'channel_not_found'}
        with self.assertRaises(AccessRevoked):
            a.fetch_page(None)
        fake.errors, fake.status = {}, {'conversations.history': 429}
        with self.assertRaises(ConnectorThrottled) as caught:
            a.fetch_page(None)
        self.assertEqual(caught.exception.retry_after, 7)
        fake.status, fake.errors = {}, {'conversations.history': 'ratelimited'}
        with self.assertRaises(ConnectorThrottled):
            a.fetch_page(None)

    def test_only_a_bot_token_and_only_read_methods(self):
        from ruleledger.ingestion.connector_contract import ConnectorRejected
        from ruleledger.ingestion.slack import SlackClient
        a, _ = adapter(token='xoxp-user-token')
        with self.assertRaises(ConnectorRejected):
            a.fetch_page(None)
        client = SlackClient(token_provider=lambda: 'xoxb-x', request=FakeSlack().request, enabled=True)
        for method in ('chat.postMessage', 'conversations.join', 'files.upload'):
            with self.subTest(method=method), self.assertRaises(ConnectorRejected):
                client.call(method)
        with self.assertRaises(ConnectorRejected):
            SlackClient(token_provider=lambda: 'xoxb-x')  # not enabled

    def test_identifiers_and_collections(self):
        from ruleledger.ingestion.connector_contract import ConnectorRejected
        from ruleledger.ingestion.slack import SlackChannelAdapter, parse_collection
        self.assertEqual(SlackChannelAdapter(**parse_collection(f'{TEAM}!!{CHANNEL}')).collection_id, f'{TEAM}!!{CHANNEL}')
        self.assertEqual(SlackChannelAdapter(team=TEAM, channel=CHANNEL).identity_issuer, f'urn:ruleledger:slack:{TEAM}')
        for bad in ('T1!!C1', f'{TEAM}!!D0DIRECT', f'{TEAM}!!{CHANNEL}!!x', 'x', f'{TEAM}!!../C1'):
            with self.subTest(bad=bad), self.assertRaises(ConnectorRejected):
                SlackChannelAdapter(**parse_collection(bad))

    def test_activation_check_refuses_a_token_for_another_workspace(self):
        from ruleledger.ingestion.connector_contract import ConnectorRejected
        a, fake = adapter()
        self.assertEqual(a.verify(), dict(team=TEAM, channel=CHANNEL, members=3, private=False))
        original = fake.request
        def other_team(method, url, **kw):
            result = original(method, url, **kw)
            if 'auth.test' in url:
                from ruleledger.ingestion.microsoft_transport import HttpResult
                return HttpResult(200, json.dumps({'ok': True, 'team_id': 'T0OTHER'}).encode())
            return result
        fake.request = other_team
        a2, _ = adapter(fake)
        with self.assertRaises(ConnectorRejected):
            a2.verify()


def signed(body: bytes, secret=SECRET, when=None):
    stamp = str(int(when if when is not None else time.time()))
    signature = 'v0=' + hmac.new(secret.encode(), b'v0:' + stamp.encode() + b':' + body, hashlib.sha256).hexdigest()
    return {'X-Slack-Request-Timestamp': stamp, 'X-Slack-Signature': signature, 'Content-Type': 'application/json'}


@unittest.skipUnless(importlib.util.find_spec('fastapi') and importlib.util.find_spec('cryptography'), 'API dependencies not installed')
class EventTests(unittest.TestCase):
    def setUp(self):
        from contextlib import contextmanager
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        from fastapi.testclient import TestClient
        from ruleledger.api.config import Settings
        from ruleledger.api.main import create_app
        from ruleledger.api.slack import SlackBinding
        public = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
        settings = Settings('org', 'https://identity.example', 'api', public, 'x', governance_database_url='x')

        @contextmanager
        def connection(_settings):
            yield object()
        self.app = TestClient(create_app(settings, governance_connection_factory=connection,
                                         slack_binding=SlackBinding(signing_secret=lambda: SECRET, team=TEAM)))

    def post(self, payload, **sign):
        body = json.dumps(payload).encode()
        return self.app.post('/slack/events', content=body, headers=signed(body, **sign))

    def event(self, **event):
        return {'type': 'event_callback', 'team_id': TEAM, 'event': {'type': 'message', 'channel': CHANNEL, **event}}

    def test_only_signed_recent_requests_are_read(self):
        with patch('ruleledger.persistence.connector_signals.signal') as signal:
            self.assertEqual(self.post(self.event(ts=ROOT), secret='b' * 32).status_code, 401)
            self.assertEqual(self.post(self.event(ts=ROOT), when=time.time() - 600).status_code, 401)  # replayed
            body = json.dumps(self.event(ts=ROOT)).encode()
            self.assertEqual(self.app.post('/slack/events', content=body, headers={'Content-Type': 'application/json'}).status_code, 401)
        self.assertFalse(signal.called)

    def test_url_verification(self):
        self.assertEqual(self.post({'type': 'url_verification', 'challenge': 'abc123'}).json(), {'challenge': 'abc123'})

    def test_messages_signal_their_thread_and_nothing_else_is_kept(self):
        collection = f'{TEAM}!!{CHANNEL}'
        with patch('ruleledger.persistence.connector_signals.signal', return_value=1) as signal:
            self.assertEqual(self.post(self.event(ts=ROOT, text='3% from Monday', user='U01PRIYA')).status_code, 200)
            self.assertEqual(signal.call_args.kwargs, dict(organization_id='org', provider='slack-channel', collection_id=collection,
                                                           resource_id=ROOT, reply=False))
            self.post(self.event(ts=REPLY, thread_ts=ROOT, text='ok'))
            self.assertEqual((signal.call_args.kwargs['resource_id'], signal.call_args.kwargs['reply']), (ROOT, True))
            self.post(self.event(subtype='message_changed', message={'ts': ROOT, 'text': 'edited'}))
            self.assertEqual((signal.call_args.kwargs['resource_id'], signal.call_args.kwargs['reply']), (ROOT, True))
            calls = signal.call_count
            for ignored in (self.event(subtype='bot_message', ts=ROOT), self.event(ts='not-a-ts'),
                            {**self.event(ts=ROOT), 'team_id': 'T0OTHER'}, {'type': 'event_callback', 'team_id': TEAM, 'event': {'type': 'reaction_added'}}):
                with self.subTest(ignored=ignored):
                    self.assertEqual(self.post(ignored).status_code, 200)
            self.assertEqual(signal.call_count, calls)
        self.assertNotIn('3% from Monday', json.dumps([str(c) for c in signal.call_args_list]))

    def test_a_failed_signal_still_answers_quickly(self):
        with patch('ruleledger.persistence.connector_signals.signal', side_effect=RuntimeError('db down')), self.assertLogs('ruleledger.slack') as logs:
            self.assertEqual(self.post(self.event(ts=ROOT)).status_code, 200)
        self.assertNotIn('db down', ' '.join(logs.output))


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class SlackDatabaseTests(unittest.TestCase):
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
        self.db.execute("SELECT set_config('ruleledger.organization_id','a',false)")
        self.db.execute("INSERT INTO organizations VALUES ('a','A')")
        self.db.execute("INSERT INTO workspaces VALUES ('a','ap','AP')")
        for principal, role in (('owner', 'owner'), ('admin', 'owner'), ('priya', 'reviewer'), ('ravi', 'employee')):
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://id.example',%s,%s,true)", (principal, principal))
        from ruleledger.persistence.authorization import IdentityReference
        self.owner = dict(organization_id='a', workspace_id='ap', identity=IdentityReference('https://id.example', 'owner'))

    def request_and_approve(self, approver='admin'):
        from ruleledger.persistence.connector_onboarding import request_microsoft_collection
        request = request_microsoft_collection(self.db, **self.owner, provider='slack-channel', collection_id=f'{TEAM}!!{CHANNEL}', authorized=True)
        self.db.execute("""INSERT INTO connector_admin_reviews (organization_id,workspace_id,request_id,reviewed_by,approved)
            VALUES ('a','ap',%s,%s,true)""", (request['request_id'], approver))
        return request['request_id']

    def test_requests_validate_slack_collections(self):
        from ruleledger.persistence.connector_onboarding import list_microsoft_requests, request_microsoft_collection
        self.assertEqual(request_microsoft_collection(self.db, **self.owner, provider='slack-channel', collection_id=f'{TEAM}!!{CHANNEL}',
                                                      authorized=True)['status'], 'awaiting_admin_validation')
        self.assertEqual([r['provider'] for r in list_microsoft_requests(self.db, **self.owner)], ['slack-channel'])
        for bad in ('T1!!C1', f'{TEAM}!!D0DIRECT'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                request_microsoft_collection(self.db, **self.owner, provider='slack-channel', collection_id=bad, authorized=True)

    def test_activation_then_sync_grants_only_linked_slack_members(self):
        from ruleledger.admin import link_slack
        from ruleledger.persistence.connectors import sync_one
        from ruleledger.persistence.slack_activation import activate_slack, slack_adapter_factory
        request_id = self.request_and_approve()
        a, fake = adapter()
        result = activate_slack(self.db, organization_id='a', workspace_id='ap', request_id=request_id, client=a._client)
        self.assertEqual(result['members'], 3)
        connection_id = result['connection_id']
        self.assertEqual(activate_slack(self.db, organization_id='a', workspace_id='ap', request_id=request_id, client=a._client)['connection_id'],
                         connection_id)  # idempotent
        self.assertEqual(self.db.execute('SELECT provider,identity_issuer FROM connector_connections').fetchone(),
                         ('slack-channel', f'urn:ruleledger:slack:{TEAM}'))
        link_slack(self.db, organization_id='a', workspace_id='ap', actor='owner', principal_id='priya', team=TEAM, user='U01PRIYA')
        link_slack(self.db, organization_id='a', workspace_id='ap', actor='owner', principal_id='ravi', team=TEAM, user='U02RAVI')
        lookup = lambda org, cid: self.db.execute('SELECT provider,collection_id FROM connector_connections WHERE organization_id=%s AND id=%s',
                                                  (org, cid)).fetchone()
        factory = slack_adapter_factory(lookup, a._client)
        self.assertTrue(sync_one(self.db, organization_id='a', connection_id=connection_id, adapter=factory('a', connection_id)))
        self.assertEqual(self.db.execute("SELECT count(*) FROM connector_resources WHERE status='active'").fetchone()[0], 2)
        grants = {p for (p,) in self.db.execute('SELECT DISTINCT principal_id FROM revision_access_grants WHERE revoked_at IS NULL').fetchall()}
        self.assertEqual(grants, {'priya', 'ravi'})  # the guest is in the channel but linked to nobody: no access

    def test_activation_needs_a_different_approver(self):
        from ruleledger.ingestion.connector_contract import ConnectorRejected
        from ruleledger.persistence.slack_activation import activate_slack
        request_id = self.request_and_approve(approver='owner')
        a, _ = adapter()
        with self.assertRaises(ConnectorRejected):
            activate_slack(self.db, organization_id='a', workspace_id='ap', request_id=request_id, client=a._client)
        self.assertEqual(self.db.execute('SELECT count(*) FROM connector_connections').fetchone()[0], 0)

    def test_signals_reach_slack_connections(self):
        from ruleledger.persistence.connector_signals import signal
        from ruleledger.persistence.slack_activation import activate_slack
        request_id = self.request_and_approve()
        a, _ = adapter()
        activate_slack(self.db, organization_id='a', workspace_id='ap', request_id=request_id, client=a._client)
        self.db.execute("UPDATE connector_schedules SET next_sync_at=now()+interval '1 hour'")
        self.assertEqual(signal(self.db, organization_id='a', provider='slack-channel', collection_id=f'{TEAM}!!{CHANNEL}', resource_id=ROOT,
                                reply=False), 1)
        self.assertTrue(self.db.execute('SELECT next_sync_at<=clock_timestamp() FROM connector_schedules').fetchone()[0])


if __name__ == '__main__':
    unittest.main()
