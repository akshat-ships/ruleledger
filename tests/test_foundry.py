"""Microsoft Foundry adapters and policy (ADR-127): US Data Zone only, redaction at egress, no fallback; no real calls."""

import importlib.util
import json
import os
from pathlib import Path
import unittest
from unittest import mock

from ruleledger.ai.foundry import FoundryClaudeModel, FoundryEmbeddingModel, embeddings_url, messages_url
from ruleledger.ai.foundry_runtime import FoundryPolicy, build_foundry_worker, foundry_models
from ruleledger.ai.gateway import InferenceRejected
from ruleledger.ai.governance import BudgetDenied

ROOT = Path(__file__).resolve().parents[1]
KEY = 'k-' + 'x' * 30
PAN = 'ABCDE' + '1234F'  # a made-up PAN, built so scanners don't mistake it for a key


def policy_config(**overrides):
    config = json.loads((ROOT / 'infrastructure/azure/foundry-policy.example.json').read_text())
    config.update(organization_id='acme', resource='acme-rl', price_valid_until='2999-12-31')
    config.update(overrides)
    return config


class Transport:
    """Records every request; answers with the queued (status, body) pairs."""

    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []

    def __call__(self, url, headers, body, timeout):
        self.requests.append((url, headers, json.loads(body), timeout))
        status, payload = self.replies.pop(0)
        return status, json.dumps(payload).encode() if not isinstance(payload, bytes) else payload


def message(text='ok', stop='end_turn', content=None):
    return {'type': 'message', 'role': 'assistant', 'stop_reason': stop,
            'content': content if content is not None else [{'type': 'text', 'text': text}],
            'usage': {'input_tokens': 12, 'output_tokens': 3}}


def claude(transport, **kwargs):
    args = dict(resource='acme-rl', deployment='claude-sonnet-5-5', approved_deployments=frozenset({'claude-sonnet-5-5'}),
                api_key=KEY, enabled=True, transport=transport)
    return FoundryClaudeModel(**{**args, **kwargs})


class FoundryClaudeTests(unittest.TestCase):
    def test_explicit_opt_in_and_approved_deployment(self):
        for change in ({'enabled': False}, {'deployment': 'claude-opus-5-5'}, {'api_key': ''}, {'resource': 'Bad_Name'},
                       {'resource': 'evil.com/x'}, {'max_output_tokens': 4096}, {'retry_throttled': 9}):
            with self.subTest(change=change), self.assertRaises(InferenceRejected):
                claude(Transport(), **change)

    def test_messages_api_request_with_redaction_and_no_temperature(self):
        transport = Transport((200, message('The limit is 500.')))
        reply = claude(transport, max_input_tokens=5000, max_output_tokens=900).complete('Answer from the rules.', f'PAN {PAN}, a/c 123456789012')
        self.assertEqual((reply.text, reply.input_tokens, reply.output_tokens), ('The limit is 500.', 12, 3))
        url, headers, body, _ = transport.requests[0]
        self.assertEqual(url, 'https://acme-rl.services.ai.azure.com/anthropic/v1/messages')
        self.assertEqual(headers['x-api-key'], KEY)
        self.assertEqual(headers['anthropic-version'], '2023-06-01')
        self.assertEqual((body['model'], body['max_tokens'], body['thinking']), ('claude-sonnet-5-5', 900, {'type': 'disabled'}))
        self.assertNotIn('temperature', body)  # Claude on Foundry refuses it
        self.assertNotIn(PAN, json.dumps(body))
        self.assertNotIn('123456789012', json.dumps(body))

    def test_input_ceiling_is_checked_before_any_call(self):
        transport = Transport()
        with self.assertRaises(BudgetDenied):
            claude(transport, max_input_tokens=50).complete('s', 'x' * 200)
        self.assertEqual(transport.requests, [])

    def test_incomplete_or_unexpected_replies_are_refused(self):
        for status, payload in ((200, message(stop='max_tokens')), (200, message(content=[])),
                                (200, message(content=[{'type': 'text', 'text': 'a'}, {'type': 'text', 'text': 'b'}])),
                                (200, message(content=[{'type': 'tool_use', 'id': 'x', 'name': 'y', 'input': {}}])),
                                (200, {**message(), 'usage': {'input_tokens': -1, 'output_tokens': 1}}),
                                (200, b'not json'), (400, {'error': {'message': f'echo of PAN {PAN}'}}),
                                (200, b'x' * 1_000_001)):
            with self.subTest(status=status, payload=str(payload)[:60]), self.assertRaises(InferenceRejected) as caught:
                claude(Transport((status, payload))).complete('s', 'd')
            self.assertNotIn(PAN, str(caught.exception))

    def test_production_never_retries_and_evaluation_waits_out_throttling(self):
        once = Transport((429, {}), (200, message()))
        with self.assertRaises(InferenceRejected):
            claude(once).complete('s', 'd')
        self.assertEqual(len(once.requests), 1)
        patient = Transport((429, {}), (529, {}), (200, message('fine')))
        with mock.patch('ruleledger.ai.foundry.time.sleep') as sleep:
            self.assertEqual(claude(patient, retry_throttled=3).complete('s', 'd').text, 'fine')
        self.assertEqual((len(patient.requests), sleep.call_count), (3, 2))

    def test_transport_failure_is_reported_without_detail(self):
        def broken(*_):
            raise OSError(f'connection to host failed with key {KEY}')
        with self.assertRaises(InferenceRejected) as caught:
            claude(broken).complete('s', 'd')
        self.assertNotIn(KEY, str(caught.exception))
        self.assertNotIn(KEY, repr(claude(Transport())))

    def test_urls_are_fixed_by_resource_name(self):
        self.assertEqual(messages_url('r1'), 'https://r1.services.ai.azure.com/anthropic/v1/messages')
        self.assertEqual(embeddings_url('r1'), 'https://r1.openai.azure.com/openai/v1/embeddings')


class FoundryEmbeddingTests(unittest.TestCase):
    def embedder(self, transport, **kwargs):
        args = dict(resource='acme-rl', approved_deployments=frozenset({'text-embedding-3-large'}), api_key=KEY, enabled=True,
                    transport=transport)
        return FoundryEmbeddingModel(**{**args, **kwargs})

    def test_1024_dimensions_redacted_and_normalised(self):
        transport = Transport((200, {'data': [{'embedding': [3.0, 4.0] + [0.0] * 1022}], 'usage': {'prompt_tokens': 7}}))
        vector, tokens = self.embedder(transport).embed_with_usage(f'Vendor PAN {PAN}')
        self.assertEqual((len(vector), round(vector[0], 3), tokens), (1024, 0.6, 7))
        url, headers, body, _ = transport.requests[0]
        self.assertEqual(url, 'https://acme-rl.openai.azure.com/openai/v1/embeddings')
        self.assertEqual((headers['api-key'], body['model'], body['dimensions']), (KEY, 'text-embedding-3-large', 1024))
        self.assertNotIn(PAN, body['input'])

    def test_refusals(self):
        with self.assertRaises(InferenceRejected):
            self.embedder(Transport(), approved_deployments=frozenset({'claude-sonnet-5-5'}))
        for payload in ({'data': [{'embedding': [1.0] * 1536}], 'usage': {'prompt_tokens': 1}},
                        {'data': [], 'usage': {'prompt_tokens': 1}}, {'data': [{'embedding': [1.0] * 1024}]}):
            with self.subTest(payload=str(payload)[:40]), self.assertRaises(ValueError):
                self.embedder(Transport((200, payload))).embed('x')
        with self.assertRaises(ValueError):
            self.embedder(Transport()).embed(' ')


class FoundryPolicyTests(unittest.TestCase):
    def test_the_example_is_valid_once_filled_in(self):
        policy = FoundryPolicy(policy_config())
        self.assertEqual((policy.location, policy.deployment_type), ('eastus2', 'DataZoneStandard'))
        self.assertIn('United States', policy.processing)
        self.assertIn('Anthropic', policy.processing)
        with self.assertRaises(BudgetDenied):
            FoundryPolicy(policy_config(price_valid_until='2000-01-01'))

    def test_nothing_that_could_leave_the_us_is_accepted(self):
        routes = policy_config()['routes']
        for change in ({'deployment_type': 'GlobalStandard'}, {'deployment_type': 'Standard'}, {'location': 'swedencentral'},
                       {'location': 'southindia'}, {'approved_models': ['gpt-5', 'claude-sonnet-5-5', 'text-embedding-3-large']},
                       {'approved_models': ['claude-sonnet-4-5', 'claude-haiku-5-5', 'text-embedding-3-large']},
                       {'routes': {**routes, 'verify': routes['generate']}},
                       {'routes': {**routes, 'embedding': {**routes['embedding'], 'max_input_tokens': 100}}},
                       {'routes': {**routes, 'generate': {**routes['generate'], 'model_id': 'text-embedding-3-large'}}},
                       {'resource': 'https://x'}, {'extra': 1}):
            with self.subTest(change=str(change)[:80]), self.assertRaises(BudgetDenied):
                FoundryPolicy(policy_config(**change))

    def test_one_worker_with_every_stage_on_foundry(self):
        policy = FoundryPolicy(policy_config())
        models = foundry_models(policy, api_key=KEY, transport=Transport())
        self.assertEqual({s: type(m).__name__ for s, m in models.items()},
                         {'embedding': 'FoundryEmbeddingModel', 'rerank': 'FoundryClaudeModel', 'generate': 'FoundryClaudeModel',
                          'verify': 'FoundryClaudeModel', 'extract': 'FoundryClaudeModel'})
        worker = build_foundry_worker(policy, api_key=KEY, connection_factory=object(), enabled=True, transport=Transport())
        self.assertEqual(worker.extraction_model.model_id, 'claude-sonnet-5-5')
        self.assertEqual(worker.answer_models['verify'].model_id, 'claude-haiku-5-5')
        with self.assertRaises(BudgetDenied):
            build_foundry_worker(policy, api_key=KEY, connection_factory=object())


def _check():
    spec = importlib.util.spec_from_file_location('foundry_check', ROOT / 'ops/azure/foundry_check.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def deployment(name, sku='DataZoneStandard', model=None, state='Succeeded'):
    return {'name': name, 'sku': {'name': sku, 'capacity': 10},
            'properties': {'model': {'format': 'Anthropic', 'name': model or name, 'version': '2'}, 'provisioningState': state}}


class FoundryCheckTests(unittest.TestCase):
    def setUp(self):
        self.check, self.policy = _check(), FoundryPolicy(policy_config())
        self.account = {'location': 'East US 2', 'kind': 'AIServices'}
        self.deployments = [deployment(m) for m in self.policy.approved_models] + [deployment('other', sku='GlobalStandard')]

    def test_us_data_zone_deployments_pass(self):
        lines = self.check.check(self.policy, self.account, self.deployments)
        self.assertEqual(len(lines), 3)
        self.assertTrue(all('DataZoneStandard' in line for line in lines))

    def test_anything_else_fails(self):
        cases = {'global': [deployment('claude-sonnet-5-5', sku='GlobalStandard')],
                 'renamed': [deployment('claude-sonnet-5-5', model='claude-opus-5-5')],
                 'pending': [deployment('claude-sonnet-5-5', state='Creating')], 'missing': []}
        for label, replaced in cases.items():
            kept = [d for d in self.deployments if d['name'] != 'claude-sonnet-5-5'] + replaced
            with self.subTest(label), self.assertRaises(self.check.CheckFailed):
                self.check.check(self.policy, self.account, kept)
        with self.assertRaises(self.check.CheckFailed):
            self.check.check(self.policy, {'location': 'swedencentral'}, self.deployments)


@unittest.skipUnless(importlib.util.find_spec('jwt') and importlib.util.find_spec('boto3'), 'AWS and API dependencies not installed')
class FoundryWorkerLaneTests(unittest.TestCase):
    """The ECS worker builds on the provider Terraform names, and only if its secret carries that provider's policy."""

    def run_lane(self, secret, provider):
        from ruleledger import aws_runtime
        env = {'RULELEDGER_AWS_RUNTIME': '1', 'RULELEDGER_LANE': 'answer', 'RULELEDGER_LIVE_BEDROCK': '1', 'AWS_REGION': 'ap-south-1',
               'RULELEDGER_ORGANIZATION_ID': 'acme', 'RULELEDGER_ACCOUNT_ID': '123456789012', 'RULELEDGER_MODEL_PROVIDER': provider,
               'RULELEDGER_DATABASE_HOST': 'db.example', 'RULELEDGER_RUNTIME_SECRET': json.dumps(secret)}
        with mock.patch.dict(os.environ, env), mock.patch.object(aws_runtime, 'database_url', return_value='postgresql://x'):
            return aws_runtime.build_worker()

    def secret(self, **extra):
        return {'organization_id': 'acme', 'database_host': 'db.example', 'rds_ca_pem': '-----BEGIN CERTIFICATE-----\nx\n',
                'passwords': {'answer': 'p' * 32}, **extra}

    def test_foundry_lane(self):
        worker = self.run_lane(self.secret(foundry_policy=policy_config(), foundry_api_key=KEY), 'foundry')
        self.assertEqual(type(worker.answer_models['generate']).__name__, 'FoundryClaudeModel')

    def test_provider_and_secret_must_agree(self):
        for secret, provider in ((self.secret(foundry_policy=policy_config(), foundry_api_key=KEY), 'bedrock'),
                                 (self.secret(foundry_policy=policy_config(), foundry_api_key=KEY, bedrock_policy={}), 'foundry'),
                                 (self.secret(foundry_policy=policy_config()), 'foundry'),
                                 (self.secret(foundry_policy=policy_config(organization_id='other'), foundry_api_key=KEY), 'foundry'),
                                 (self.secret(foundry_policy=policy_config(), foundry_api_key=KEY), 'openai')):
            with self.subTest(provider=provider, keys=sorted(secret)), self.assertRaises(RuntimeError):
                self.run_lane(secret, provider)


if __name__ == '__main__':
    unittest.main()
