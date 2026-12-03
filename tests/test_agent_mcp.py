"""Agent API (MCP) contract checks with synthetic tokens; no network, no model calls."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import importlib.util
import unittest
from unittest.mock import Mock

MODERN = '2026-07-28'
RULE = {'claim_id': 'price-tolerance', 'version_id': 'v2', 'statement': 'Price tolerance is 2% of line value.',
        'valid_from': datetime(2026, 5, 1, tzinfo=UTC), 'valid_to': None, 'recorded_at': datetime(2026, 4, 20, tzinfo=UTC),
        'applicability': {}, 'evidence': [{'source_id': 'manual:memo', 'revision_id': 'r1', 'locator': 'line:3'}], 'score': 0.4}


@unittest.skipUnless(importlib.util.find_spec('jwt') and importlib.util.find_spec('fastapi'), 'API dependencies not installed')
class AgentApiTests(unittest.TestCase):
    def setUp(self):
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public = self.key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
        self.search = Mock(return_value=[RULE])
        self.read = Mock(return_value={k: v for k, v in RULE.items() if k not in ('claim_id', 'score')})
        self.feed = Mock(return_value=[{'change_id': 'pub-1', 'topic': 'Price tolerance', 'acknowledged': False}])

    def client(self, *, enabled=True, governance=True, origins=(), public_url='https://api.ruleledger.example'):
        from fastapi.testclient import TestClient
        from ruleledger.api.config import Settings
        from ruleledger.api.main import create_app
        settings = Settings('org', 'https://identity.example', 'ruleledger-api', self.public, 'not-used',
                            governance_database_url='not-used' if governance else None, enable_agent_api=enabled,
                            agent_allowed_origins=origins, public_url=public_url)

        @contextmanager
        def connection(_settings, *a, **k):
            yield object()
        from unittest.mock import patch
        with patch('ruleledger.api.main.search_claims', self.search), patch('ruleledger.api.main.read_claim', self.read), \
                patch('ruleledger.persistence.changes.change_feed', self.feed):
            return TestClient(create_app(settings, connection_factory=connection, governance_connection_factory=connection))

    def token(self, sub='staff'):
        import jwt
        now = datetime.now(UTC)
        return jwt.encode(dict(iss='https://identity.example', aud='ruleledger-api', sub=sub, iat=now, exp=now + timedelta(minutes=5)),
                          self.key, algorithm='RS256', headers={'typ': 'at+jwt'})

    def modern(self, client, method, params=None, *, name=None, headers=None, id_=1):
        params = dict(params or {})
        params['_meta'] = {'io.modelcontextprotocol/protocolVersion': MODERN, 'io.modelcontextprotocol/clientInfo': {'name': 't', 'version': '1'},
                           'io.modelcontextprotocol/clientCapabilities': {}}
        h = {'Authorization': f'Bearer {self.token()}', 'Accept': 'application/json, text/event-stream', 'MCP-Protocol-Version': MODERN,
             'Mcp-Method': method}
        if name is not None:
            h['Mcp-Name'] = name
        h.update(headers or {})
        return client.post('/v1/workspaces/ap/mcp', json={'jsonrpc': '2.0', 'id': id_, 'method': method, 'params': params}, headers=h)

    def call(self, client, tool, arguments):
        return self.modern(client, 'tools/call', {'name': tool, 'arguments': arguments}, name=tool)

    def test_off_unless_enabled(self):
        self.assertEqual(self.client(enabled=False).post('/v1/workspaces/ap/mcp', json={}).status_code, 404)

    def test_requires_a_token_and_points_to_the_resource_metadata(self):
        client = self.client()
        result = client.post('/v1/workspaces/ap/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})
        self.assertEqual(result.status_code, 401)
        metadata = 'https://api.ruleledger.example/.well-known/oauth-protected-resource/v1/workspaces/ap/mcp'
        self.assertEqual(result.headers['WWW-Authenticate'], f'Bearer resource_metadata="{metadata}"')
        doc = client.get('/.well-known/oauth-protected-resource/v1/workspaces/ap/mcp').json()
        self.assertEqual(doc['resource'], 'https://api.ruleledger.example/v1/workspaces/ap/mcp')
        self.assertEqual(doc['authorization_servers'], ['https://identity.example'])
        bad = client.post('/v1/workspaces/ap/mcp', json={}, headers={'Authorization': 'Bearer not-a-token'})
        self.assertEqual(bad.status_code, 401)

    def test_browser_origins_must_be_allowed(self):
        denied = self.modern(self.client(), 'tools/list', headers={'Origin': 'https://evil.example'})
        self.assertEqual(denied.status_code, 403)
        allowed = self.modern(self.client(origins=('https://copilot.contoso.example',)), 'tools/list', headers={'Origin': 'https://copilot.contoso.example'})
        self.assertEqual(allowed.status_code, 200)

    def test_discover_and_list_are_read_only(self):
        client = self.client()
        found = self.modern(client, 'server/discover').json()['result']
        self.assertEqual(found['resultType'], 'complete')
        self.assertIn(MODERN, found['supportedVersions'])
        self.assertEqual(found['capabilities'], {'tools': {'listChanged': False}})
        tools = self.modern(client, 'tools/list').json()['result']['tools']
        self.assertEqual([t['name'] for t in tools], ['search_rules', 'get_rule', 'list_rule_changes'])
        self.assertTrue(all(t['annotations']['readOnlyHint'] and not t['annotations']['destructiveHint'] for t in tools))
        no_governance = self.modern(self.client(governance=False), 'tools/list').json()['result']['tools']
        self.assertEqual([t['name'] for t in no_governance], ['search_rules', 'get_rule'])

    def test_search_uses_the_callers_identity_and_the_requested_date(self):
        result = self.call(self.client(), 'search_rules', {'question': 'price tolerance', 'as_of': '2026-05-01', 'context': {'client': 'Northwind'}})
        self.assertEqual(result.status_code, 200)
        body = result.json()['result']
        self.assertFalse(body['isError'])
        rule = body['structuredContent']['rules'][0]
        self.assertEqual((rule['claim_id'], rule['effective_from'], rule['sources'][0]['locator']), ('price-tolerance', '2026-05-01T00:00:00+00:00', 'line:3'))
        self.assertIn('Price tolerance is 2% of line value.', body['content'][0]['text'])
        kwargs = self.search.call_args.kwargs
        self.assertEqual((kwargs['organization_id'], kwargs['workspace_id'], kwargs['identity'].subject), ('org', 'ap', 'staff'))
        self.assertEqual(kwargs['valid_at'], datetime(2026, 5, 1, 12, tzinfo=UTC))  # a date means midday UTC
        self.assertEqual(kwargs['context'], {'client': 'Northwind'})

    def test_get_rule_reports_absence_without_detail(self):
        client = self.client()
        found = self.call(client, 'get_rule', {'claim_id': 'price-tolerance', 'as_of': '2026-06-01T09:00:00+05:30'}).json()['result']
        self.assertTrue(found['structuredContent']['found'])
        self.assertEqual(self.read.call_args.kwargs['valid_at'].utcoffset(), timedelta(hours=5, minutes=30))
        self.read.return_value = None
        missing = self.call(client, 'get_rule', {'claim_id': 'secret-rule'}).json()['result']
        self.assertEqual((missing['isError'], missing['structuredContent']['found']), (False, False))

    def test_invalid_arguments_are_tool_errors_the_model_can_fix(self):
        client = self.client()
        for args, phrase in (({'question': 'x', 'as_of': '2026-05-01T09:00:00'}, 'time zone'), ({'question': ''}, '1 to 1000'),
                             ({'question': 'x', 'limit': 50}, '1 to 10'), ({'question': 'x', 'sql': 'drop'}, 'Unknown argument'),
                             ({'question': 'x', 'context': {'client': 7}}, 'context')):
            with self.subTest(args=args):
                body = self.call(client, 'search_rules', args).json()['result']
                self.assertTrue(body['isError'])
                self.assertIn(phrase, body['content'][0]['text'])
        unknown = self.call(client, 'delete_rule', {}).json()
        self.assertEqual(unknown['error']['code'], -32602)

    def test_changes_come_from_the_permission_checked_feed(self):
        body = self.call(self.client(), 'list_rule_changes', {'limit': 5}).json()['result']
        self.assertEqual(body['structuredContent']['changes'][0]['change_id'], 'pub-1')
        self.assertEqual((self.feed.call_args.kwargs['limit'], self.feed.call_args.kwargs['identity'].subject), (5, 'staff'))

    def test_modern_headers_must_match_the_body(self):
        client = self.client()
        cases = (
            dict(headers={'Mcp-Method': 'tools/list'}, method='server/discover'),
            dict(headers={}, method='tools/call', params={'name': 'search_rules', 'arguments': {'question': 'x'}}, name='get_rule'),
            dict(headers={'MCP-Protocol-Version': '2025-11-25'}, method='tools/list'),  # header says legacy, _meta says modern
        )
        for case in cases:
            with self.subTest(case=case):
                result = self.modern(client, case['method'], case.get('params'), name=case.get('name'), headers=case['headers'])
                self.assertEqual((result.status_code, result.json()['error']['code']), (400, -32020))
        encoded = self.modern(client, 'tools/call', {'name': 'get_rule', 'arguments': {'claim_id': 'price-tolerance'}}, name='=?base64?Z2V0X3J1bGU=?=')
        self.assertEqual(encoded.status_code, 200)  # Base64 sentinel decoded before comparing
        self.assertEqual(self.modern(client, 'resources/list').status_code, 404)

    def test_unsupported_versions_list_what_is_supported(self):
        result = self.client().post('/v1/workspaces/ap/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
                                    headers={'Authorization': f'Bearer {self.token()}', 'Accept': 'application/json', 'MCP-Protocol-Version': '1900-01-01'})
        self.assertEqual(result.status_code, 400)
        error = result.json()['error']
        self.assertEqual((error['code'], error['data']['requested']), (-32022, '1900-01-01'))
        self.assertIn('2025-11-25', error['data']['supported'])

    def test_legacy_clients_initialize_and_call_tools_without_sessions(self):
        client = self.client()
        headers = {'Authorization': f'Bearer {self.token()}', 'Accept': 'application/json, text/event-stream'}
        init = client.post('/v1/workspaces/ap/mcp', headers=headers, json={'jsonrpc': '2.0', 'id': 0, 'method': 'initialize',
                           'params': {'protocolVersion': '2025-11-25', 'capabilities': {}, 'clientInfo': {'name': 'copilot', 'version': '1'}}})
        self.assertEqual(init.json()['result']['protocolVersion'], '2025-11-25')
        self.assertNotIn('Mcp-Session-Id', init.headers)
        self.assertEqual(client.post('/v1/workspaces/ap/mcp', headers=headers, json={'jsonrpc': '2.0', 'method': 'notifications/initialized'}).status_code, 202)
        headers['MCP-Protocol-Version'] = '2025-11-25'
        result = client.post('/v1/workspaces/ap/mcp', headers=headers, json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                             'params': {'name': 'search_rules', 'arguments': {'question': 'price tolerance'}}}).json()['result']
        self.assertNotIn('resultType', result)
        self.assertEqual(result['structuredContent']['rules'][0]['statement'], 'Price tolerance is 2% of line value.')
        self.assertEqual(client.get('/v1/workspaces/ap/mcp').status_code, 405)

    def test_failures_do_not_echo_private_content(self):
        self.search.side_effect = RuntimeError('db password=hunter2 question=salary of Priya')
        result = self.call(self.client(), 'search_rules', {'question': 'salary of Priya'})
        self.assertEqual(result.status_code, 503)
        self.assertNotIn('hunter2', result.text)
        self.assertNotIn('Priya', result.text)

    def test_tool_calls_are_rate_limited_per_person(self):
        from ruleledger.api import agent_mcp
        client = self.client()
        statuses = [self.call(client, 'get_rule', {'claim_id': 'price-tolerance'}).status_code for _ in range(agent_mcp.CALLS_PER_MINUTE + 1)]
        self.assertEqual(statuses[:-1], [200] * agent_mcp.CALLS_PER_MINUTE)
        self.assertEqual(statuses[-1], 429)
        self.assertEqual(self.modern(client, 'tools/list').status_code, 200)  # listing is not a tool call


if __name__ == '__main__':
    unittest.main()
