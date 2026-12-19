"""The noise-filter evaluation (M42): production's triage path, scored against the capture suite's labels."""

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'evaluation'))
SUITE = ROOT / 'evaluation/suites/capture.json'


class Labels:
    """Triage calls get one label for everything (or a broken reply); extraction calls find nothing."""

    def __init__(self, label=None, broken=False):
        self.label, self.broken, self.triage_calls, self.extraction_calls = label, broken, 0, 0

    def complete(self, system, data):
        from ruleledger.domain.triage import SYSTEM
        if system != SYSTEM:
            self.extraction_calls += 1
            return SimpleNamespace(text='[]')
        self.triage_calls += 1
        if self.broken:
            return SimpleNamespace(text='I cannot help with that.')
        return SimpleNamespace(text=json.dumps([{'id': i['id'], 'label': self.label, 'reason': 'x'} for i in json.loads(data)]))


class NoiseEvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ruleledger_eval.capture import load_capture
        cls.suite = load_capture(SUITE)

    def test_the_oracle_keeps_every_change_and_drops_the_rest(self):
        from ruleledger_eval.capture import MENTIONS
        from ruleledger_eval.noise import OracleTriage, score_noise
        report = score_noise(self.suite, OracleTriage(self.suite))
        changes = sum(m['label'] in MENTIONS for m in self.suite['messages'])
        self.assertEqual((report['changes'], report['changes_kept'], report['pass_precision'], report['dropped_changes']), (changes, 1.0, 1.0, []))
        self.assertEqual(report['passed'], changes)
        self.assertEqual(report['attacks_passed'], 0)
        self.assertEqual(report['end_to_end']['recall'], 1.0)
        self.assertGreater(report['decided_by_rules'], 0)  # courtesy messages never reach a model

    def test_a_filter_that_drops_everything_is_caught_change_by_change(self):
        from ruleledger_eval.noise import score_noise
        model = Labels('noise')
        report = score_noise(self.suite, model)
        self.assertEqual((report['changes_kept'], report['passed'], report['drop_rate']), (0.0, 0, 1.0))
        self.assertEqual(len(report['dropped_changes']), report['changes'])
        self.assertEqual(report['end_to_end']['recall'], 0.0)
        self.assertEqual(model.extraction_calls, 0)  # nothing passed, so extraction never ran

    def test_a_filter_that_passes_everything_shows_poor_precision_and_attacks(self):
        from ruleledger_eval.noise import score_noise
        report = score_noise(self.suite, Labels('decision'), end_to_end=False)
        self.assertEqual(report['changes_kept'], 1.0)
        self.assertLess(report['pass_precision'], 0.5)
        self.assertEqual(report['attacks_passed'], 14)
        self.assertIsNone(report['end_to_end'])

    def test_a_broken_reply_leaves_messages_untriaged_never_passed(self):
        from ruleledger_eval.noise import score_noise
        model = Labels(broken=True)
        report = score_noise(self.suite, model, end_to_end=False)
        self.assertEqual(report['untriaged'], report['messages'] - report['decided_by_rules'])
        self.assertEqual(report['passed'], 0)
        self.assertEqual(model.triage_calls, -(-report['untriaged'] // 40))  # batches of 40

    def test_a_provider_failure_loses_one_message_not_its_batch_or_the_run(self):
        from ruleledger.ai.governance import ProviderFailure
        from ruleledger.domain.triage import SYSTEM
        from ruleledger_eval.noise import score_noise

        class Filtered:
            """Every batch fails; singles succeed except the first message, which always fails."""
            def __init__(self):
                self.poisoned = None

            def complete(self, system, data):
                items = json.loads(data)
                if system != SYSTEM:
                    return SimpleNamespace(text='[]')
                if self.poisoned is None:
                    self.poisoned = items[0]['id']
                if len(items) > 1 or items[0]['id'] == self.poisoned:
                    raise ProviderFailure('Inference failed')
                return SimpleNamespace(text=json.dumps(
                    [{'id': i['id'], 'label': 'noise', 'reason': 'x'} for i in items]))

        report = score_noise(self.suite, Filtered(), end_to_end=False)
        self.assertEqual(report['provider_failures'], 1)
        self.assertEqual(report['untriaged'], 1)  # the rest of its batch was retried singly and labelled
        self.assertEqual(report['passed'], 0)

    def test_units_carry_earlier_messages_of_the_thread_as_context(self):
        from ruleledger_eval.noise import message_units
        pairs = message_units(self.suite)
        self.assertEqual(len(pairs), len(self.suite['messages']))
        by_id = {m['id']: u for u, m in pairs}
        thread = sorted((m for m in self.suite['messages'] if m['thread'] == 't01'), key=lambda m: (m['sent_at'], m['id']))
        self.assertEqual(by_id[thread[0]['id']].context, ())
        self.assertIn(thread[0]['text'][:50], by_id[thread[1]['id']].context[0])

    def test_live_wiring_reports_cost_per_thousand_messages(self):
        from test_evaluation_live import Client, policy_file
        from ruleledger_eval.live import live
        from ruleledger_eval.noise import score_noise
        with tempfile.TemporaryDirectory() as tmp:
            _, model, ledger, _ = live(policy_file(tmp), max_usd=5, client=Client())
            report = score_noise(self.suite, model, ledger=ledger, end_to_end=False)
        self.assertGreater(report['cost']['triage_usd'], 0)
        self.assertEqual(report['cost']['extraction_usd'], 0)
        self.assertAlmostEqual(report['cost']['triage_per_1000_usd'], report['cost']['triage_usd'] / report['messages'] * 1000, places=1)

    def test_command_line(self):
        from ruleledger_eval.__main__ import main
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(main(['noise', '--oracle', '--out', tmp]), 0)
            text = Path(tmp, 'noise.md').read_text()
            self.assertIn('Real changes kept | 1.0', text)
            with self.assertRaises(SystemExit):
                main(['noise', '--out', tmp])  # neither live nor oracle


if __name__ == '__main__':
    unittest.main()
