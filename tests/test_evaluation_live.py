"""Live evaluation wiring, with a stand-in Bedrock client: production's governed path, a hard spending cap (ADR-112)."""

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'evaluation'))


class Client:
    meta = SimpleNamespace(region_name='ap-south-1')

    def __init__(self):
        self.calls = []

    def count_tokens(self, **args):
        raise AssertionError('profile models must not call CountTokens')

    def converse(self, **args):
        self.calls.append(args['modelId'])
        return {'stopReason': 'end_turn', 'output': {'message': {'content': [{'text': '[]'}]}}, 'usage': {'inputTokens': 100, 'outputTokens': 10}}


def policy_file(tmp, **change):
    data = json.loads((ROOT / 'infrastructure/aws-staging/bedrock-policy.ap-south-1.example.json').read_text())
    for route in data['routes'].values():
        route.update(input_rate=3000, output_rate=15000 if route['max_output_tokens'] else 0)
    data.update({'price_valid_until': '2999-12-31', **change})
    path = Path(tmp, 'policy.json')
    path.write_text(json.dumps(data))
    return path


class LiveEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_models_are_production_governed_and_costed(self):
        from ruleledger.ai.governance import GovernedModel
        from ruleledger_eval.live import live
        client = Client()
        answer, extract, ledger, label = live(policy_file(self.tmp.name), max_usd=5, client=client)
        self.assertEqual(set(answer), {'embedding', 'reranker', 'generator', 'verifier'})
        self.assertTrue(all(isinstance(m, GovernedModel) for m in (*answer.values(), extract)))
        extract.complete('system', 'document')
        self.assertEqual(client.calls, ['in.anthropic.claude-sonnet-5'])
        self.assertEqual(ledger.summary()['by_stage']['extract']['calls'], 1)
        self.assertEqual(ledger.spent, 100 * 3000 + 10 * 15000)
        self.assertIn('extract=in.anthropic.claude-sonnet-5', label)

    def test_the_cap_stops_calls_before_they_are_sent(self):
        from ruleledger.ai.governance import BudgetDenied
        from ruleledger_eval.live import live
        client = Client()
        _, extract, _, _ = live(policy_file(self.tmp.name), max_usd=0.01, client=client)  # one extract ceiling is ~$0.22
        with self.assertRaises(BudgetDenied):
            extract.complete('system', 'document')
        self.assertEqual(client.calls, [])

    def test_the_workers_own_rules_apply(self):
        from ruleledger.ai.governance import BudgetDenied
        from ruleledger_eval.live import live
        for change in ({'price_valid_until': '2000-01-01'}, {'region': 'us-east-1'}):  # expired prices; in. profile outside India
            with self.subTest(change=change), self.assertRaises(BudgetDenied):
                live(policy_file(self.tmp.name, **change), max_usd=5, client=Client())
        with self.assertRaises(ValueError):
            live(policy_file(self.tmp.name), max_usd=500, client=Client())


if __name__ == '__main__':
    unittest.main()


DB = __import__('os').environ.get('RULELEDGER_TEST_DATABASE_URL')


class EmbeddingClient(Client):
    """Stand-in Bedrock: Titan returns the scripted hash embedding; every Claude call returns empty JSON."""
    def invoke_model(self, **args):
        import io
        from ruleledger_eval.models import HashEmbedding
        text = json.loads(args['body'])['inputText']
        self.calls.append(args['modelId'])
        return {'body': io.BytesIO(json.dumps({'embedding': HashEmbedding().embed(text), 'inputTextTokenCount': 7}).encode())}


@unittest.skipUnless(DB, 'RULELEDGER_TEST_DATABASE_URL not set')
class LiveSuiteWiringTests(unittest.TestCase):
    def test_the_harness_runs_end_to_end_on_live_models_and_counts_the_cost(self):
        import psycopg
        from ruleledger_eval.corpus import load_suite
        from ruleledger_eval.live import live
        from ruleledger_eval.run import run_suite
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        client = EmbeddingClient()
        models, _, ledger, _ = live(policy_file(tmp.name), max_usd=5, client=client)
        suite = load_suite(ROOT / 'evaluation/suites/halden.json')
        suite['cases'] = [c for c in suite['cases'] if c['id'] in ('direct-price', 'abstain-leave')]
        with psycopg.connect(DB, autocommit=True) as connection:
            report = run_suite(connection, suite, models=models, adversaries=False)
        self.assertEqual(report['models'], 'live')
        self.assertEqual(len(report['cases']), 2)
        stages = ledger.summary()['by_stage']
        self.assertGreater(stages['embedding']['calls'], 8)  # the corpus and both questions were embedded through the ledger
        self.assertIn('in.anthropic.claude-haiku-4-5-20251001-v1:0', client.calls)  # the reranker was asked
        self.assertGreater(ledger.spent, 0)
        # A model that returns nothing useful must not produce a confident wrong answer.
        self.assertEqual(report['metrics']['wrong_answers'], 0)
        self.assertEqual(report['metrics']['answered_uncovered'], 0)
