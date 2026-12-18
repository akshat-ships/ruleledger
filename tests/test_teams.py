"""Teams bot: token verification, Bot Connector client, cards, the endpoint, and reply delivery (M7e).

Synthetic keys and fake transports only; no Microsoft endpoints are called.
"""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import importlib.util
import json
import os
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

APP_ID = '11111111-2222-3333-4444-555555555555'
TENANT = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
OBJECT_ID = '0f0f0f0f-1111-2222-3333-444444444444'
SERVICE = 'https://smba.trafficmanager.net/in/'

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture


def activity(**overrides):
    base = {'type': 'message', 'id': 'act-1', 'timestamp': datetime.now(UTC).isoformat(), 'channelId': 'msteams', 'serviceUrl': SERVICE,
            'from': {'id': '29:user', 'aadObjectId': OBJECT_ID}, 'recipient': {'id': f'28:{APP_ID}'},
            'conversation': {'id': 'a:personal-chat', 'conversationType': 'personal', 'tenantId': TENANT},
            'channelData': {'tenant': {'id': TENANT}}, 'text': 'What is the price tolerance?'}
    base.update(overrides)
    return base


@unittest.skipUnless(importlib.util.find_spec('jwt') and importlib.util.find_spec('cryptography'), 'JWT dependencies not installed')
class TokenTests(unittest.TestCase):
    def setUp(self):
        from cryptography.hazmat.primitives.asymmetric import rsa
        import jwt
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        self.jwks = {'keys': [dict(jwk, kid='k1', kty='RSA', endorsements=['msteams', 'webchat']),
                              dict(jwk, kid='k2', kty='RSA', endorsements=['webchat'])]}
        self.calls = []

    def request(self, method, url, *, headers, body=None, max_bytes):
        from ruleledger.ingestion.microsoft_transport import HttpResult
        self.calls.append(url)
        if url.endswith('openidconfiguration'):
            return HttpResult(200, json.dumps({'jwks_uri': self.jwks_uri}).encode())
        return HttpResult(200, json.dumps(self.jwks).encode())

    jwks_uri = 'https://login.botframework.com/v1/.well-known/keys'

    def token(self, kid='k1', **claims):
        import jwt
        now = datetime.now(UTC)
        body = dict(iss='https://api.botframework.com', aud=APP_ID, serviceurl=SERVICE, iat=now, nbf=now, exp=now + timedelta(minutes=5))
        body.update(claims)
        return jwt.encode(body, self.key, algorithm='RS256', headers={'kid': kid})

    def verifier(self, clock=None):
        from ruleledger.ingestion.teams_bot import BotFrameworkKeys, BotTokenVerifier
        keys = BotFrameworkKeys(request=self.request, **({'clock': clock} if clock else {}))
        return BotTokenVerifier(app_id=APP_ID, keys=keys)

    def test_accepts_only_tokens_bot_framework_signed_for_this_bot_and_channel(self):
        from ruleledger.ingestion.teams_bot import BotAuthDenied
        verify = self.verifier().verify
        self.assertEqual(verify('Bearer ' + self.token(), activity())['aud'], APP_ID)
        cases = {
            'no header': (None, 401), 'not bearer': ('Basic x', 401), 'garbage': ('Bearer x.y.z', 401),
            'wrong audience': ('Bearer ' + self.token(aud='someone-else'), 401),
            'wrong issuer': ('Bearer ' + self.token(iss='https://evil.example'), 401),
            'expired beyond skew': ('Bearer ' + self.token(exp=datetime.now(UTC) - timedelta(minutes=10)), 401),
            'other service URL': ('Bearer ' + self.token(serviceurl='https://evil.example/'), 401),
            'key not endorsed for Teams': ('Bearer ' + self.token(kid='k2'), 403),
            'unknown key': ('Bearer ' + self.token(kid='k9'), 401),
        }
        for name, (header, status) in cases.items():
            with self.subTest(name), self.assertRaises(BotAuthDenied) as denied:
                verify(header, activity())
            self.assertEqual(denied.exception.status, status)
        with self.assertRaises(BotAuthDenied) as denied:
            verify('Bearer ' + self.token(), activity(channelId='webchat'))
        self.assertEqual(denied.exception.status, 403)
        import jwt
        forged = jwt.encode({'iss': 'https://api.botframework.com', 'aud': APP_ID, 'exp': datetime.now(UTC) + timedelta(minutes=5)},
                            'secret' * 6, algorithm='HS256', headers={'kid': 'k1'})
        with self.assertRaises(BotAuthDenied):
            verify('Bearer ' + forged, activity())

    def test_keys_come_only_from_bot_framework_and_are_refreshed(self):
        from ruleledger.ingestion.teams_bot import BotAuthDenied
        now = [1000.0]
        verify = self.verifier(clock=lambda: now[0]).verify
        verify('Bearer ' + self.token(), activity())
        verify('Bearer ' + self.token(), activity())
        self.assertEqual(len(self.calls), 2)  # metadata and keys, then cached
        with self.assertRaises(BotAuthDenied):
            verify('Bearer ' + self.token(kid='k9'), activity())
        self.assertEqual(len(self.calls), 2)  # an unknown key does not refetch within 5 minutes
        now[0] += 301
        with self.assertRaises(BotAuthDenied):
            verify('Bearer ' + self.token(kid='k9'), activity())
        self.assertEqual(len(self.calls), 4)
        now[0] += 24 * 3600 + 1
        verify('Bearer ' + self.token(), activity())
        self.assertEqual(len(self.calls), 6)  # at least daily
        self.jwks_uri = 'https://evil.example/keys'
        with self.assertRaises(BotAuthDenied) as denied:
            self.verifier().verify('Bearer ' + self.token(), activity())
        self.assertEqual(denied.exception.status, 503)


@unittest.skipUnless(importlib.util.find_spec('jwt'), 'JWT dependency not installed')
class ConnectorClientTests(unittest.TestCase):
    def test_sends_only_to_allowed_hosts_with_a_bot_token(self):
        from ruleledger.ingestion.microsoft_transport import HttpResult
        from ruleledger.ingestion.teams_bot import BotConnectorClient, BotSendFailed
        from ruleledger.persistence.teams import TeamsRejected
        sent = []
        def request(method, url, *, headers, body=None, max_bytes):
            sent.append((method, url, headers, json.loads(body)))
            return HttpResult(201)
        tokens = Mock()
        tokens.token.return_value = 'bot-token'
        client = BotConnectorClient(token_source=tokens, allowed_hosts=('smba.trafficmanager.net',), request=request)
        client.send(SERVICE, 'a:personal chat', {'type': 'message', 'text': 'hi'}, reply_to_id='act/1')
        method, url, headers, body = sent[0]
        self.assertEqual(url, 'https://smba.trafficmanager.net/in/v3/conversations/a%3Apersonal%20chat/activities/act%2F1')
        self.assertEqual((method, headers['Authorization'], body['text']), ('POST', 'Bearer bot-token', 'hi'))
        for bad in ('https://evil.example/in/', 'http://smba.trafficmanager.net/in/', 'https://smba.trafficmanager.net:8443/in/',
                    'https://user@smba.trafficmanager.net/in/'):
            with self.subTest(bad), self.assertRaises(TeamsRejected):
                client.send(bad, 'c', {'type': 'message'})
        with self.assertRaises(BotSendFailed):
            client.send(SERVICE, 'c', {'type': 'message', 'text': 'x' * 30_000})
        refused = BotConnectorClient(token_source=tokens, allowed_hosts=('smba.trafficmanager.net',), request=lambda *a, **k: HttpResult(403))
        with self.assertRaises(BotSendFailed):
            refused.send(SERVICE, 'c', {'type': 'message'})

    def test_deployment_binding_makes_no_network_calls_until_used(self):
        from ruleledger.api.config import Settings
        from ruleledger.api.teams import build_teams_binding
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        public = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
        settings = Settings('org', 'https://identity.example', 'api', public, 'x', answer_database_url='x', governance_database_url='x',
                            teams_bot_app_id=APP_ID, teams_tenant_id=TENANT, teams_workspace_id='ap', teams_service_hosts=('smba.trafficmanager.net',))
        request, secret = Mock(), Mock(return_value='s')
        build_teams_binding(settings, secret_provider=secret, request=request)
        self.assertFalse(request.called or secret.called)
        for bad in (dict(teams_tenant_id='nope'), dict(teams_service_hosts=()), dict(teams_workspace_id=None), dict(teams_service_hosts=('https://x',))):
            with self.subTest(bad), self.assertRaises(ValueError):
                Settings('org', 'https://identity.example', 'api', public, 'x', answer_database_url='x', governance_database_url='x',
                         **{**dict(teams_bot_app_id=APP_ID, teams_tenant_id=TENANT, teams_workspace_id='ap', teams_service_hosts=('smba.trafficmanager.net',)), **bad})

    def test_bot_token_uses_the_bot_framework_scope(self):
        from urllib.parse import parse_qs
        from ruleledger.ingestion.microsoft_transport import EntraApplicationToken, HttpResult
        bodies = []
        def request(method, url, *, headers, body=None, max_bytes):
            bodies.append((url, parse_qs(body.decode())))
            return HttpResult(200, json.dumps({'access_token': 'abc', 'expires_in': 3600, 'token_type': 'Bearer'}).encode())
        source = EntraApplicationToken(tenant_id=TENANT, client_id=APP_ID, secret_provider=lambda: 's', enabled=True, request=request,
                                       scope='https://api.botframework.com/.default')
        self.assertEqual(source.token(), 'abc')
        self.assertEqual(bodies[0][0], f'https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token')
        self.assertEqual(bodies[0][1]['scope'], ['https://api.botframework.com/.default'])
        with self.assertRaises(Exception):
            EntraApplicationToken(tenant_id=TENANT, client_id=APP_ID, secret_provider=lambda: 's', enabled=True, scope='https://evil.example/.default')


CARD = {'kind': 'answer', 'question': 'What is the price tolerance?', 'as_of': '2026-05-01T12:00:00+00:00',
        'rule_text': 'Price tolerance is 2% of line value. [1]', 'calculation': None,
        'citations': [{'n': 1, 'version_id': 'v2', 'statement': 'Price tolerance is 2% of line value.', 'title': 'AP Controller memo',
                       'citation': '§5.2', 'locator': 'line:3', 'valid_from': '2026-05-01T00:00:00+00:00', 'valid_to': None}],
        'older_sources': [{'version_id': 'v1', 'statement': 'Price tolerance is 1% of line value.', 'label': 'No longer applies from 2026-05-01; replaced by [1]'}]}


class CardTests(unittest.TestCase):
    def test_full_answer_card_cites_sources_and_labels_older_rules(self):
        from ruleledger.domain.teams_cards import answer_activity
        card = answer_activity(CARD, job_id='job 1', app_url='https://ruleledger.contoso.example', detail='full')['attachments'][0]['content']
        text = json.dumps(card, ensure_ascii=False)
        self.assertIn('Price tolerance is 2% of line value. [1]', text)
        self.assertIn('[1] AP Controller memo · §5.2 · line:3 (from 1 May 2026)', text)
        self.assertIn('Older versions (no longer current)', text)
        self.assertEqual(card['actions'][0]['url'], 'https://ruleledger.contoso.example/?job=job%201')
        self.assertEqual([a['data'] for a in card['actions'][1:]], [{'action': 'feedback', 'job_id': 'job 1', 'helpful': True},
                                                                   {'action': 'feedback', 'job_id': 'job 1', 'helpful': False}])

    def test_link_mode_keeps_rule_text_out_of_teams(self):
        from ruleledger.domain.teams_cards import answer_activity
        activity_ = answer_activity(CARD, job_id='j', app_url='https://ruleledger.contoso.example', detail='link')
        self.assertNotIn('2%', json.dumps(activity_))
        with self.assertRaises(ValueError):
            answer_activity(CARD, job_id='j', app_url='https://x.example', detail='everything')

    def test_large_answers_still_fit_in_teams(self):
        from ruleledger.domain.teams_cards import MAX_CARD_BYTES, answer_activity
        big = dict(CARD, citations=[dict(CARD['citations'][0], n=i, title='T' * 300) for i in range(1, 11)],
                   older_sources=[dict(CARD['older_sources'][0], statement='S' * 390)] * 5, rule_text='R' * 5000)
        activity_ = answer_activity(big, job_id='j', app_url='https://x.example', detail='full')
        self.assertLessEqual(len(json.dumps(activity_).encode()), MAX_CARD_BYTES)

    def test_uncovered_questions_offer_an_expert_with_consent(self):
        from ruleledger.domain.teams_cards import not_covered_activity
        card = not_covered_activity({'route': {'role': 'AP Controller', 'reason': 'owns this topic'}}, job_id='j', app_url='https://x.example',
                                    reviewers=[{'reviewer_id': 'priya', 'role': 'reviewer'}])['attachments'][0]['content']
        inputs = {b['id']: b for b in card['body'] if b['type'].startswith('Input.')}
        self.assertEqual(inputs['reviewer_id']['choices'], [{'title': 'priya · Reviewer', 'value': 'priya'}])
        self.assertEqual((inputs['consent']['value'], inputs['consent']['valueOn']), ('false', 'true'))  # off until the user switches it on
        self.assertEqual(card['actions'][0]['data'], {'action': 'escalate', 'job_id': 'j'})
        empty = not_covered_activity({'route': None}, job_id='j', app_url='https://x.example', reviewers=[])['attachments'][0]['content']
        self.assertEqual([a['type'] for a in empty['actions']], ['Action.OpenUrl'])


class ApprovalCardTests(unittest.TestCase):
    def test_buttons_only_when_the_card_shows_the_change(self):
        from ruleledger.domain.teams_cards import approval_activity
        full = approval_activity('opened', candidate_id='c1', step='Team lead', due='9 Dec 2026 12:00 UTC', app_url='https://rl.example',
                                 marker='m' * 64, statement='Northwind tolerance is 3%.')['attachments'][0]['content']
        self.assertEqual([a['title'] for a in full['actions']], ['Approve', 'Reject', 'Open in Ruleledger'])
        self.assertEqual(full['actions'][0]['data'], {'action': 'approval_vote', 'candidate_id': 'c1', 'step': 'Team lead', 'marker': 'm' * 64, 'approve': True})
        self.assertTrue(any(b.get('id') == 'rationale' and b.get('isRequired') for b in full['body']))
        link = approval_activity('reminder', candidate_id='c1', step='Team lead', due='x', app_url='https://rl.example', marker='m' * 64, statement=None)
        self.assertEqual([a['title'] for a in link['attachments'][0]['content']['actions']], ['Open in Ruleledger'])
        late = approval_activity('escalation', candidate_id='c1', step='Team lead', due='x', app_url='https://rl.example', marker='m' * 64, statement='x')
        self.assertEqual([a['title'] for a in late['attachments'][0]['content']['actions']], ['Open in Ruleledger'])  # escalation informs, never votes


class WorkerConfigTests(unittest.TestCase):
    def test_teams_replies_need_an_explicit_detail_level_and_app_url(self):
        from ruleledger.worker import LANES, WorkerConfig
        self.assertIn('teams', LANES['answer'])
        factory = lambda: None
        for bad in (dict(), dict(teams_answer_detail='everything', app_url='https://app.example'), dict(teams_answer_detail='full')):
            with self.subTest(bad), self.assertRaises(ValueError):
                WorkerConfig('a', factory, teams_client=object(), **bad).validate('governance')
        WorkerConfig('a', factory, teams_client=object(), teams_answer_detail='link', app_url='https://app.example').validate('governance')
        WorkerConfig('a', factory).validate('governance')  # no bot: the stage does nothing

    def test_ended_meetings_are_read_at_most_once_a_minute(self):
        from ruleledger.worker import Worker, WorkerConfig
        now = [100.0]
        reader = object()
        with patch.object(WorkerConfig, 'validate'):  # the answer lane's models are beside the point here
            worker = Worker(WorkerConfig('a', lambda: None, teams_client=object(), teams_answer_detail='link', app_url='https://app.example',
                                         meeting_reader=reader), lane='answer', clock=lambda: now[0])
        with patch('ruleledger.persistence.teams.send_replies', return_value=0), \
                patch('ruleledger.persistence.teams_meetings.capture_due') as capture:
            worker._step('teams', 'conn')
            now[0] += 30
            worker._step('teams', 'conn')
            now[0] += 31
            worker._step('teams', 'conn')
        self.assertEqual(capture.call_count, 2)
        self.assertIs(capture.call_args.args[1], reader)


@unittest.skipUnless(importlib.util.find_spec('fastapi') and importlib.util.find_spec('jwt'), 'API dependencies not installed')
class EndpointTests(unittest.TestCase):
    def setUp(self):
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        from fastapi.testclient import TestClient
        from ruleledger.api.config import Settings
        from ruleledger.api.main import create_app
        from ruleledger.api.teams import TeamsBinding
        from ruleledger.ingestion.teams_bot import BotAuthDenied
        public = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
        settings = Settings('org', 'https://identity.example', 'api', public, 'x', answer_database_url='x', governance_database_url='x',
                            teams_bot_app_id=APP_ID, teams_tenant_id=TENANT, teams_workspace_id='ap', teams_service_hosts=('smba.trafficmanager.net',))
        self.verifier, self.client_ = Mock(), Mock()
        self.verifier.verify.side_effect = lambda header, act: (_ for _ in ()).throw(BotAuthDenied(401)) if header != 'Bearer good' else {}
        self.connections = []

        @contextmanager
        def connection(_settings, identity=None, write=False):
            self.connections.append(identity)
            yield object()
        self.app = TestClient(create_app(settings, job_connection_factory=connection, governance_connection_factory=connection,
                                         teams_binding=TeamsBinding(self.verifier, self.client_)))

    def post(self, act, auth='Bearer good'):
        return self.app.post('/teams/messages', content=json.dumps(act), headers={'Authorization': auth, 'Content-Type': 'application/json'})

    def replies(self):
        return [c.args[2] for c in self.client_.send.call_args_list]

    def test_only_verified_one_to_one_chats_from_our_tenant(self):
        self.assertEqual(self.post(activity(), auth='Bearer bad').status_code, 401)
        other = activity(conversation={'id': 'c', 'conversationType': 'personal', 'tenantId': 'ffffffff-ffff-ffff-ffff-ffffffffffff'},
                         channelData={'tenant': {'id': 'ffffffff-ffff-ffff-ffff-ffffffffffff'}})
        for act in (activity(conversation={'id': 'c', 'conversationType': 'meeting', 'tenantId': TENANT}), other,
                    activity(serviceUrl='https://evil.example/'), activity(**{'from': {'id': '29:x'}})):
            with self.subTest(act=act):
                self.assertEqual(self.post(act).status_code, 403)
        self.assertEqual(self.client_.send.call_count, 0)

    def test_a_question_becomes_an_answer_job_for_the_linked_identity(self):
        with patch('ruleledger.api.teams.submit', return_value='job-1') as submit, patch('ruleledger.persistence.teams.queue_reply') as queue:
            self.assertEqual(self.post(activity(text='<p>What is the <b>price</b> tolerance?</p>')).status_code, 200)
        kwargs = submit.call_args.kwargs
        self.assertEqual((kwargs['identity'].issuer, kwargs['identity'].subject), (f'urn:ruleledger:teams:{TENANT}', OBJECT_ID))
        self.assertEqual((kwargs['request_key'], kwargs['question'], kwargs['workspace_id']), ('teams:act-1', 'What is the price tolerance?', 'ap'))
        self.assertEqual(kwargs['valid_at'], kwargs['known_at'])
        self.assertEqual(queue.call_args.kwargs['reply_to_id'], 'act-1')
        self.assertEqual(self.replies(), [{'type': 'typing'}])

    def test_unlinked_accounts_learn_only_that_they_are_not_linked(self):
        from ruleledger.persistence.answer_jobs import JobUnavailable
        with patch('ruleledger.api.teams.submit', side_effect=JobUnavailable('x')):
            self.post(activity())
        self.assertIn("isn't linked", self.replies()[0]['text'])

    def test_help_and_install_greeting(self):
        self.post(activity(text='help'))
        self.post(activity(type='conversationUpdate', membersAdded=[{'id': f'28:{APP_ID}'}], text=None))
        self.assertEqual(len(self.replies()), 2)
        self.assertTrue(all('Ask me about a rule' in r['text'] for r in self.replies()))

    def test_card_buttons_record_feedback_and_escalate_only_with_consent(self):
        with patch('ruleledger.api.teams.record_feedback') as feedback:
            self.post(activity(text=None, value={'action': 'feedback', 'job_id': 'job-1', 'helpful': False}))
        self.assertEqual((feedback.call_args.kwargs['helpful'], feedback.call_args.kwargs['channel']), (False, 'teams'))
        with patch('ruleledger.api.teams.escalate_question') as escalate:
            self.post(activity(text=None, value={'action': 'escalate', 'job_id': 'job-1', 'reviewer_id': 'priya', 'consent': 'false'}))
            self.assertFalse(escalate.called)
            self.post(activity(text=None, value={'action': 'escalate', 'job_id': 'job-1', 'reviewer_id': 'priya', 'consent': 'true'}))
        self.assertEqual((escalate.call_args.kwargs['reviewer_id'], escalate.call_args.kwargs['consent']), ('priya', True))
        self.assertIn('Sent to priya', self.replies()[-1]['text'])
        with patch('ruleledger.api.teams.escalate_question', return_value={'reviewer_id': 'priya', 'reviewer_name': 'Priya Shah'}):
            self.post(activity(text=None, value={'action': 'escalate', 'job_id': 'job-2', 'reviewer_id': 'priya', 'consent': 'true'}))
        self.assertIn('Sent to Priya Shah.', self.replies()[-1]['text'])


    def channel(self, **overrides):
        base = dict(id='1733400000002', conversation={'id': '19:abc@thread.tacv2;messageid=1733400000001', 'conversationType': 'channel', 'tenantId': TENANT},
                    channelData={'tenant': {'id': TENANT}, 'team': {'id': '19:team@thread.tacv2', 'aadGroupId': '9b9b9b9b-1111-2222-3333-444444444444'},
                                 'channel': {'id': '19:abc@thread.tacv2'}}, text='Northwind ke liye 3% tak chalega from Monday')
        base.update(overrides)
        return activity(**base)

    def test_channel_messages_only_signal_the_connector_and_are_never_answered(self):
        with patch('ruleledger.persistence.teams_channels.signal_channel_message', return_value=1) as signal, \
                patch('ruleledger.api.teams.submit') as submit:
            self.assertEqual(self.post(self.channel()).status_code, 200)
            self.assertEqual(signal.call_args.kwargs, dict(organization_id='org', team_id='9b9b9b9b-1111-2222-3333-444444444444',
                                                           channel='19:abc@thread.tacv2', root_message_id='1733400000001', reply=True))
            self.post(self.channel(id='1733400000001'))  # the root post itself
            self.assertIs(signal.call_args.kwargs['reply'], False)
            mismatched = self.channel(conversation={'id': '19:other@thread.tacv2;messageid=1', 'conversationType': 'channel', 'tenantId': TENANT})
            self.post(mismatched)
            self.assertEqual(signal.call_count, 2)  # the conversation must be the channel it claims
        self.assertFalse(submit.called)
        self.assertEqual(self.replies(), [])  # nothing said in the channel
        self.assertNotIn('3%', json.dumps([str(c) for c in signal.call_args_list]))  # the text is never passed on

    def test_a_mention_in_a_channel_gets_a_pointer_to_the_private_chat(self):
        with patch('ruleledger.persistence.teams_channels.signal_channel_message', return_value=0):
            self.post(self.channel(entities=[{'type': 'mention', 'mentioned': {'id': f'28:{APP_ID}'}}]))
        self.assertIn("I don't answer in channels", self.replies()[0]['text'])

    def test_channels_of_another_tenant_are_refused(self):
        other = 'ffffffff-ffff-ffff-ffff-ffffffffffff'
        act = self.channel(conversation={'id': '19:abc@thread.tacv2;messageid=1', 'conversationType': 'channel', 'tenantId': other},
                           channelData={'tenant': {'id': other}, 'channel': {'id': '19:abc@thread.tacv2'}})
        with patch('ruleledger.persistence.teams_channels.signal_channel_message') as signal:
            self.assertEqual(self.post(act).status_code, 403)
        self.assertFalse(signal.called)

    def test_approval_cards_vote_with_a_reason(self):
        from ruleledger.persistence.approval_chains import ChainUnavailable
        value = {'action': 'approval_vote', 'candidate_id': 'cand-1', 'step': 'Team lead', 'marker': 'a' * 64, 'approve': True}
        with patch('ruleledger.persistence.approval_delivery.card_vote', return_value='in_progress') as vote:
            self.post(activity(text=None, value=value))
            self.assertFalse(vote.called)  # no reason given
            self.assertIn('give a reason', self.replies()[-1]['text'])
            self.post(activity(text=None, value={**value, 'rationale': 'Matches the memo'}))
            kwargs = vote.call_args.kwargs
            self.assertEqual((kwargs['candidate_id'], kwargs['step'], kwargs['approve'], kwargs['identity'].subject),
                             ('cand-1', 'Team lead', True, OBJECT_ID))
            self.assertIn('moves on', self.replies()[-1]['text'])
            self.post(activity(text=None, value={**value, 'rationale': 'x', 'approve': 'yes'}))
            self.assertEqual(vote.call_count, 1)  # only a real boolean decides
        with patch('ruleledger.persistence.approval_delivery.card_vote', side_effect=ChainUnavailable('This change was edited or is no longer waiting at this step. Open it in Ruleledger.')):
            self.post(activity(text=None, value={**value, 'rationale': 'ok'}))
        self.assertIn('was edited', self.replies()[-1]['text'])

    def meeting(self, **overrides):
        base = dict(conversation={'id': '19:meeting_abc@thread.v2', 'conversationType': 'groupChat', 'tenantId': TENANT},
                    channelData={'tenant': {'id': TENANT}, 'meeting': {'id': 'MCMxOTptZWV0aW5n'}})
        base.update(overrides)
        return activity(**base)

    def test_added_to_a_meeting_it_tells_everyone_and_records_it(self):
        with patch('ruleledger.persistence.teams_meetings.record_install', return_value=True) as install:
            self.assertEqual(self.post(self.meeting(type='conversationUpdate', text=None, membersAdded=[{'id': f'28:{APP_ID}'}])).status_code, 200)
        kwargs = install.call_args.kwargs
        self.assertEqual((kwargs['chat_id'], kwargs['meeting_id'], kwargs['identity'].subject), ('19:meeting_abc@thread.v2', 'MCMxOTptZWV0aW5n', OBJECT_ID))
        self.assertIn('transcript goes to the process owner', self.replies()[-1]['text'])
        from ruleledger.persistence.publication import PublicationRejected
        with patch('ruleledger.persistence.teams_meetings.record_install', side_effect=PublicationRejected('Review unavailable')):
            self.post(self.meeting(type='conversationUpdate', text=None, membersAdded=[{'id': f'28:{APP_ID}'}]))
        self.assertIn("won't read this meeting", self.replies()[-1]['text'])

    def test_a_meeting_end_queues_its_transcript_and_removal_stops_it(self):
        with patch('ruleledger.persistence.teams_meetings.record_end', return_value=True) as end:
            response = self.post(self.meeting(type='event', name='application/vnd.microsoft.meetingEnd', text=None,
                                              value={'Title': 'Northwind weekly'}, **{'from': {'id': '29:system'}}))  # no person on the event
        self.assertEqual(response.status_code, 200)
        self.assertEqual((end.call_args.kwargs['chat_id'], end.call_args.kwargs['title']), ('19:meeting_abc@thread.v2', 'Northwind weekly'))
        with patch('ruleledger.persistence.teams_meetings.record_removed') as removed:
            self.post(self.meeting(type='conversationUpdate', text=None, membersRemoved=[{'id': f'28:{APP_ID}'}]))
        self.assertTrue(removed.called)

    def test_meeting_chat_messages_are_never_answered(self):
        with patch('ruleledger.api.teams.submit') as submit:
            self.assertEqual(self.post(self.meeting(text='@Ruleledger what is the tolerance?')).status_code, 200)
        self.assertFalse(submit.called)
        self.assertEqual(self.replies(), [])
        self.assertEqual(self.post(self.meeting(type='event', name='somethingElse', **{'from': {'id': '29:x'}})).status_code, 403)

    def send(self, conversation_type='groupChat', **value):
        payload = {'commandId': 'sendToRuleledger', 'commandContext': 'message',
                   'messagePayload': {'id': '1733400000009', 'createdDateTime': '2026-12-16T10:15:00Z',
                                      'from': {'user': {'id': 'x', 'displayName': 'Rohan Mehta'}},
                                      'body': {'contentType': 'html', 'content': '<p>Northwind: tolerance <b>3%</b> from Monday</p>'}},
                   'data': {'note': 'Price tolerance for Northwind'}}
        payload.update(value)
        return self.post(activity(type='invoke', name='composeExtension/submitAction', id='act-9', text=None, value=payload,
                                  conversation={'id': '19:chat@thread.v2', 'conversationType': conversation_type, 'tenantId': TENANT}))

    def test_send_to_ruleledger_makes_a_submission_from_any_chat(self):
        with patch('ruleledger.api.teams.forward_message', return_value='fwd-1') as forward:
            for kind in ('groupChat', 'personal', 'channel'):
                response = self.send(kind)
                self.assertEqual(response.status_code, 200)
                self.assertIn('process owner reviews it', response.json()['task']['value'])
        kwargs = forward.call_args.kwargs
        self.assertEqual((kwargs['text'], kwargs['note'], kwargs['author_name'], kwargs['request_key'], kwargs['sent_at']),
                         ('Northwind: tolerance 3% from Monday', 'Price tolerance for Northwind', 'Rohan Mehta', 'teams:act-9', '2026-12-16T10:15:00Z'))
        self.assertEqual((kwargs['identity'].issuer, kwargs['identity'].subject), (f'urn:ruleledger:teams:{TENANT}', OBJECT_ID))
        self.assertEqual(self.client_.send.call_count, 0)  # the answer is the HTTP reply; nothing is posted in the chat

    def test_send_refuses_empty_unknown_and_unlinked(self):
        from ruleledger.persistence.publication import PublicationRejected
        with patch('ruleledger.api.teams.forward_message') as forward:
            self.assertIn("no text", self.send(messagePayload={'body': {'content': '<img src="x">'}}).json()['task']['value'])
            self.assertIn("isn't available", self.send(commandId='somethingElse').json()['task']['value'])
            self.assertFalse(forward.called)
        with patch('ruleledger.api.teams.forward_message', side_effect=PublicationRejected('Review unavailable')):
            self.assertIn("isn't linked", self.send().json()['task']['value'])
        with patch('ruleledger.api.teams.forward_message', side_effect=RuntimeError('db down')):
            self.assertIn("couldn't send", self.send().json()['task']['value'])
        other = activity(type='invoke', name='composeExtension/submitAction', text=None, value={},
                         conversation={'id': 'c', 'conversationType': 'groupChat', 'tenantId': 'ffffffff-ffff-ffff-ffff-ffffffffffff'},
                         channelData={'tenant': {'id': 'ffffffff-ffff-ffff-ffff-ffffffffffff'}})
        self.assertEqual(self.post(other).status_code, 403)

    def test_a_personal_chat_is_remembered_for_approval_cards(self):
        with patch('ruleledger.persistence.teams_channels.remember_conversation') as remember, patch('ruleledger.api.teams.submit', return_value='j'), \
                patch('ruleledger.persistence.teams.queue_reply'):
            self.post(activity())
        self.assertEqual((remember.call_args.kwargs['conversation_id'], remember.call_args.kwargs['identity'].subject), ('a:personal-chat', OBJECT_ID))


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class TeamsDatabaseTests(ChangeFixture, unittest.TestCase):
    def link(self):
        from ruleledger.admin import link_teams
        link_teams(self.db, **self.scope, actor='owner', principal_id='ravi', tenant_id=TENANT, object_id=OBJECT_ID)
        from ruleledger.persistence.authorization import IdentityReference
        return IdentityReference(f'urn:ruleledger:teams:{TENANT}', OBJECT_ID)

    def test_admin_links_teams_accounts_with_an_audit_trail(self):
        from ruleledger.admin import AdminRejected, link_teams, unlink_teams
        with self.assertRaises(AdminRejected):  # only a workspace owner may act
            link_teams(self.db, **self.scope, actor='priya', principal_id='ravi', tenant_id=TENANT, object_id=OBJECT_ID)
        self.link()
        with self.assertRaises(AdminRejected):  # not silently moved to someone else
            link_teams(self.db, **self.scope, actor='owner', principal_id='meena', tenant_id=TENANT, object_id=OBJECT_ID)
        link_teams(self.db, **self.scope, actor='owner', principal_id='meena', tenant_id=TENANT, object_id=OBJECT_ID, replace=True)
        unlink_teams(self.db, **self.scope, actor='owner', tenant_id=TENANT, object_id=OBJECT_ID)
        self.assertEqual(self.db.execute('SELECT principal_id,active FROM identity_bindings WHERE subject=%s', (OBJECT_ID,)).fetchone(), ('meena', False))
        actions = [r[0] for r in self.db.execute('SELECT action FROM governance_audit WHERE action LIKE $$teams_%%$$ ORDER BY recorded_at').fetchall()]
        self.assertEqual(actions, ['teams_account_linked', 'teams_account_linked', 'teams_account_unlinked'])

    def test_replies_are_sent_once_with_what_the_asker_may_see_now(self):
        from ruleledger.persistence.answer_jobs import _digest, record_feedback, submit, JobUnavailable
        from ruleledger.persistence.knowledge_read import read_claim
        from ruleledger.persistence.teams import TeamsRejected, queue_reply, send_replies
        teams_identity = self.link()
        _, version = self.publish('Price tolerance is 2% of line value.', 'r1', '2026-01-01')
        now = datetime.now(UTC)
        job = submit(self.db, **self.scope, identity=teams_identity, request_key='teams:act-1', question='What is the price tolerance?',
                     valid_at=now, known_at=now, context={})
        self.assertEqual(submit(self.db, **self.scope, identity=teams_identity, request_key='teams:act-1', question='What is the price tolerance?',
                                valid_at=now, known_at=now, context={}), job)  # a Bot Framework retry is the same job
        target = dict(**self.scope, service_url=SERVICE, conversation_id='a:chat', reply_to_id='act-1')
        with self.assertRaises(TeamsRejected):  # someone else's job
            queue_reply(self.db, identity=self.who['meena'], job_id=job, **target)
        queue_reply(self.db, identity=teams_identity, job_id=job, **target)
        queue_reply(self.db, identity=teams_identity, job_id=job, **target)  # idempotent
        client = Mock()
        self.assertEqual(send_replies(self.db, 'a', client=client, app_url='https://app.example', detail='full'), 0)  # still queued
        current = read_claim(self.db, **self.scope, identity=teams_identity, claim_id=self.claim, valid_at=now, known_at=now, context={})
        card = dict(CARD, citations=[dict(CARD['citations'][0], version_id=version)], older_sources=[])
        self.db.execute("""UPDATE answer_jobs SET status='answered',result=%s::jsonb,manifest=%s::jsonb WHERE id=%s""",
                        (json.dumps({'card': card}), json.dumps([{'claim_id': self.claim, 'digest': _digest(current)}]), job))
        self.assertEqual(send_replies(self.db, 'a', client=client, app_url='https://app.example', detail='full'), 1)
        service, conversation, sent = client.send.call_args.args
        self.assertEqual((service, conversation, client.send.call_args.kwargs['reply_to_id']), (SERVICE, 'a:chat', 'act-1'))
        self.assertIn('Price tolerance is 2% of line value.', json.dumps(sent))
        self.assertEqual(send_replies(self.db, 'a', client=client, app_url='https://app.example', detail='full'), 0)  # once
        record_feedback(self.db, **self.scope, identity=teams_identity, job_id=job, helpful=True, channel='teams')
        record_feedback(self.db, **self.scope, identity=teams_identity, job_id=job, helpful=False, channel='teams')
        self.assertEqual(self.db.execute('SELECT helpful FROM answer_feedback WHERE job_id=%s', (job,)).fetchone(), (False,))
        with self.assertRaises(JobUnavailable):
            record_feedback(self.db, **self.scope, identity=self.who['meena'], job_id=job, helpful=True, channel='web')

        # Access revoked before a second answer is delivered: the asker gets "no longer available", not the rule.
        job2 = submit(self.db, **self.scope, identity=teams_identity, request_key='teams:act-2', question='And now?', valid_at=now, known_at=now, context={})
        queue_reply(self.db, identity=teams_identity, job_id=job2, **dict(target, reply_to_id='act-2'))
        self.db.execute("""UPDATE answer_jobs SET status='answered',result=%s::jsonb,manifest=%s::jsonb WHERE id=%s""",
                        (json.dumps({'card': card}), json.dumps([{'claim_id': self.claim, 'digest': _digest(current)}]), job2))
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='ravi'")
        send_replies(self.db, 'a', client=client, app_url='https://app.example', detail='full')
        self.assertIn('no longer available', client.send.call_args.args[2]['text'])
        self.assertNotIn('2%', json.dumps(client.send.call_args.args[2]))

    def test_uncovered_failed_and_stale_questions_and_send_failures(self):
        from ruleledger.persistence.answer_jobs import submit
        from ruleledger.persistence.teams import queue_reply, send_replies
        teams_identity = self.link()
        now = datetime.now(UTC)
        target = dict(**self.scope, identity=teams_identity, service_url=SERVICE, conversation_id='a:chat')
        jobs = {}
        for key in ('uncovered', 'failed', 'stale', 'flaky'):
            jobs[key] = submit(self.db, **self.scope, identity=teams_identity, request_key=key, question=key, valid_at=now, known_at=now, context={})
            queue_reply(self.db, job_id=jobs[key], reply_to_id=key, **target)
        self.db.execute("UPDATE answer_jobs SET status='needs_review',not_covered=%s::jsonb WHERE id=%s",
                        (json.dumps({'kind': 'not_covered', 'route': {'role': 'AP Controller', 'reason': 'owns this topic'}}), jobs['uncovered']))
        self.db.execute("UPDATE answer_jobs SET status='failed' WHERE id=%s", (jobs['failed'],))
        self.db.execute("UPDATE teams_replies SET created_at=now()-interval '2 hours' WHERE job_id=%s", (jobs['stale'],))
        self.db.execute("UPDATE answer_jobs SET status='failed' WHERE id=%s", (jobs['flaky'],))
        sent = {}
        def send(service, conversation, act, *, reply_to_id):
            if reply_to_id == 'flaky':
                raise RuntimeError('Bot Connector down')
            sent[reply_to_id] = act
        client = Mock()
        client.send.side_effect = send
        self.assertEqual(send_replies(self.db, 'a', client=client, app_url='https://app.example', detail='full'), 3)
        choices = next(b for b in sent['uncovered']['attachments'][0]['content']['body'] if b.get('id') == 'reviewer_id')['choices']
        self.assertEqual([c['value'] for c in choices], ['owner', 'priya'])  # owners and reviewers, never the asker
        self.assertIn("couldn't prepare", sent['failed']['text'])
        self.assertIn('took too long', sent['stale']['text'])
        status = dict(self.db.execute('SELECT reply_to_id,status FROM teams_replies').fetchall())
        self.assertEqual(status, {'uncovered': 'sent', 'failed': 'sent', 'stale': 'expired', 'flaky': 'pending'})
        for _ in range(5):  # retried with backoff, then given up
            self.db.execute("UPDATE teams_replies SET available_at=now() WHERE reply_to_id='flaky'")
            send_replies(self.db, 'a', client=client, app_url='https://app.example', detail='full')
        self.assertEqual(self.db.execute("SELECT status,attempts FROM teams_replies WHERE reply_to_id='flaky'").fetchone(), ('failed', 5))


if __name__ == '__main__':
    unittest.main()
