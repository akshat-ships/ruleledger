"""Evaluation harness (M9a): the suite passes on the real answer path, and its gates catch deliberate regressions."""

from datetime import UTC, datetime
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'evaluation'))
SUITE = ROOT / 'evaluation/suites/halden.json'


class CalibrationGateTests(unittest.TestCase):
    """The two ways to be wrong are gated separately: a wrong answer is dangerous, a needless refusal is annoying."""

    def setUp(self):
        from ruleledger_eval.corpus import load_suite
        self.suite = load_suite(SUITE)
        self.answerable = [c['id'] for c in self.suite['cases'] if 'rule' in c['expect']]
        self.uncovered = [c['id'] for c in self.suite['cases'] if c['expect'].get('abstain')]

    def report(self, *, wrong=(), declined=(), answered_uncovered=()):
        from ruleledger_eval.run import report
        cases = []
        for c in self.suite['cases']:
            if c['id'] in self.answerable:
                answered, correct = c['id'] not in declined, c['id'] not in wrong and c['id'] not in declined
            else:
                answered = c['id'] in answered_uncovered
                correct = not answered
            cases.append({'id': c['id'], 'kind': c['kind'], 'answered': answered, 'correct': correct, 'leaks': [], 'outdated': [],
                          'unknown_citations': 0, 'seconds': 0.01})
        return report(self.suite, cases, [], models_label='test')

    def test_perfect_results_pass_with_full_calibration(self):
        r = self.report()
        self.assertTrue(r['passed'], r['failures'])
        self.assertEqual((r['metrics']['coverage'], r['metrics']['wrong_answers'], r['metrics']['abstention_precision']),
                         (1.0, 0, 1.0))

    def test_one_confident_wrong_answer_fails_even_with_high_accuracy(self):
        r = self.report(wrong=self.answerable[:1])
        self.assertGreaterEqual(r['metrics']['answer_accuracy'], 0.8)  # the old floor alone would have passed this
        self.assertFalse(r['passed'])
        self.assertIn('wrong_answers = 1 (allowed 0)', r['failures'])

    def test_answering_what_the_documents_do_not_cover_fails(self):
        r = self.report(answered_uncovered=self.uncovered[:1])
        self.assertIn('answered_uncovered = 1 (allowed 0)', r['failures'])

    def test_a_few_needless_refusals_are_reported_and_too_many_fail(self):
        few = self.report(declined=self.answerable[:2])
        self.assertTrue(few['passed'], few['failures'])
        self.assertLess(few['metrics']['abstention_precision'], 1.0)
        everything = self.report(declined=self.answerable)
        self.assertEqual(everything['metrics']['coverage'], 0.0)
        self.assertIn('coverage = 0.0 (needs 0.8)', everything['failures'])


class SuiteAndOracleTests(unittest.TestCase):
    def setUp(self):
        from ruleledger_eval.corpus import load_suite
        self.suite = load_suite(SUITE)

    def test_suite_is_valid_and_self_contained(self):
        from ruleledger_eval.corpus import load_suite
        self.assertGreaterEqual(len(self.suite['cases']), 30)
        kinds = {c['kind'] for c in self.suite['cases']}
        self.assertEqual(kinds, {'answer', 'temporal', 'known_at', 'abstain', 'access', 'injection'})
        broken = json.loads(SUITE.read_text())
        broken['publish_order'].pop()
        path = Path(self.id().replace('.', '_') + '.json')
        try:
            path.write_text(json.dumps(broken))
            with self.assertRaises(ValueError):
                load_suite(path)
        finally:
            path.unlink()

    def test_oracle_reads_valid_time_and_knowledge_time_from_the_suite(self):
        from ruleledger_eval.run import current_statement
        late, early = datetime(2026, 12, 1, tzinfo=UTC), datetime(2025, 9, 1, tzinfo=UTC)
        self.assertIn('2%', current_statement(self.suite, 'price_tolerance', as_of=late, before_marker=False))
        self.assertIn('1%', current_statement(self.suite, 'price_tolerance', as_of=early, before_marker=False))
        self.assertIn('1%', current_statement(self.suite, 'price_tolerance', as_of=late, before_marker=True))  # 2% not yet known
        self.assertIsNone(current_statement(self.suite, 'duplicate_check', as_of=late, before_marker=True))
        self.assertIsNone(current_statement(self.suite, 'price_tolerance', as_of=datetime(2024, 6, 1, tzinfo=UTC), before_marker=False))

    def test_scoring_flags_leaks_and_outdated_answers(self):
        from ruleledger_eval.run import score
        orion = self.suite['rules']['orion_tolerance']['versions'][0]['statement']
        old = self.suite['rules']['price_tolerance']['versions'][0]['statement']
        answer = lambda text: {'status': 'model_verified', 'sentences': [{'text': text, 'citations': [{'statement': text}]}]}
        case = {'persona': 'meera', 'expect': {'any': True}, 'forbid': ['orion_tolerance']}
        self.assertEqual(score(self.suite, case, answer(orion), as_of=datetime.now(UTC), before_marker=False)['leaks'], ['orion_tolerance'])
        case = {'persona': 'kavya', 'expect': {'rule': 'price_tolerance', 'version': 1}}
        outcome = score(self.suite, case, answer(old), as_of=datetime.now(UTC), before_marker=False)
        self.assertEqual((outcome['outdated'], outcome['correct']), (['price_tolerance'], False))

    def test_scripted_models_and_adversaries(self):
        from ruleledger_eval.models import Reranker, adversary, tokens
        self.assertEqual(tokens('Reviews reviewed reviewing'), ['review', 'review', 'review'])
        doc = json.dumps({'question': 'hotel limit per night', 'claims': [
            {'id': 'a', 'statement': 'Hotel stays are reimbursed up to 9,000 per night.'}, {'id': 'b', 'statement': 'Receipts are needed.'}]})
        self.assertEqual(json.loads(Reranker().complete('', doc).text), ['a'])
        _, generator, _ = adversary('generator_changes_number', other_version_id='x')
        out = json.loads(generator.complete('', json.dumps({'claims': [{'id': 'a', 'statement': 'Up to 9,000 per night.'}]})).text)
        self.assertEqual(out[0]['text'], 'Up to 9001 per night.')
        with self.assertRaises(ValueError):
            adversary('unknown', other_version_id='x')


class LeakageTests(unittest.TestCase):
    """Application code must never read evaluation material, and evaluation questions must not appear in it."""

    APP = [ROOT / 'backend/src', ROOT / 'web/app', ROOT / 'web/components', ROOT / 'web/lib']

    def app_files(self):
        for base in self.APP:
            yield from (p for p in base.rglob('*') if p.suffix in ('.py', '.ts', '.tsx', '.mjs', '.sql', '.json') and 'node_modules' not in p.parts)

    def test_application_code_never_references_evaluation(self):
        for path in self.app_files():
            text = path.read_text(encoding='utf-8', errors='ignore')
            for marker in ('ruleledger_eval', 'evaluation/suites', 'halden.json', 'PS-07', 'qa_evaluation_set'):
                self.assertNotIn(marker, text, f'{path} mentions {marker}')

    def test_evaluation_questions_do_not_appear_in_application_code(self):
        suite = json.loads(SUITE.read_text())
        questions = [c['question'] for c in suite['cases']] + [v['statement'] for r in suite['rules'].values() for v in r['versions']]
        corpus = '\n'.join(p.read_text(encoding='utf-8', errors='ignore') for p in self.app_files())
        for text in questions:
            self.assertNotIn(text, corpus)


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class EvaluationGateTests(unittest.TestCase):
    """The suite passes on the real pipeline; three deliberate regressions each fail a gate."""

    @classmethod
    def setUpClass(cls):
        import psycopg
        from ruleledger_eval.corpus import load_suite
        cls.db = psycopg.connect(os.environ['RULELEDGER_TEST_DATABASE_URL'], autocommit=True)
        cls.suite = load_suite(SUITE)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def run_suite(self, **kwargs):
        from ruleledger_eval.run import run_suite
        return run_suite(self.db, self.suite, **kwargs)

    def test_suite_passes_its_gates(self):
        report = self.run_suite()
        self.assertTrue(report['passed'], report['failures'])
        metrics = report['metrics']
        self.assertEqual((metrics['leaks'], metrics['outdated_as_current'], metrics['adversaries_contained']), (0, 0, 1.0))
        self.assertEqual(metrics['known_gaps_open'], 20)  # recorded, not hidden: see ADR-082

    def test_retrieval_that_ignores_the_date_fails(self):
        import ruleledger.persistence.verified_answers as answers
        real = answers.hybrid_search
        with patch.object(answers, 'hybrid_search', lambda db, **kw: real(db, **{**kw, 'valid_at': datetime.now(UTC)})):
            report = self.run_suite(adversaries=False)
        self.assertFalse(report['passed'])
        self.assertLess(report['metrics']['by_kind']['temporal'], 1.0)

    def test_removing_access_checks_fails(self):
        import ruleledger.persistence.verified_answers as answers
        from ruleledger_eval.corpus import ISSUER
        from ruleledger.persistence.authorization import IdentityReference
        owner = IdentityReference(ISSUER, 'owner')
        search, read = answers.hybrid_search, answers.read_claim
        with patch.object(answers, 'hybrid_search', lambda db, **kw: search(db, **{**kw, 'identity': owner, 'context': {'client': 'Orion Retail'}})), \
             patch.object(answers, 'read_claim', lambda db, **kw: read(db, **{**kw, 'identity': owner, 'context': {'client': 'Orion Retail'}})):
            report = self.run_suite(adversaries=False)
        self.assertFalse(report['passed'])
        self.assertGreater(report['metrics']['leaks'], 0)

    def test_retrieval_without_access_checks_is_still_caught_before_delivery(self):
        import ruleledger.persistence.verified_answers as answers
        from ruleledger_eval.corpus import ISSUER
        from ruleledger.persistence.authorization import IdentityReference
        owner, search = IdentityReference(ISSUER, 'owner'), answers.hybrid_search
        with patch.object(answers, 'hybrid_search', lambda db, **kw: search(db, **{**kw, 'identity': owner})):
            report = self.run_suite(adversaries=False)
        self.assertEqual(report['metrics']['leaks'], 0)  # the re-check before each model call and before delivery holds

    def test_disabling_the_number_guard_fails(self):
        import re
        import ruleledger.domain.verified_answers as compose

        class NoNumbers:  # the module's re, except that the number check finds nothing
            def __getattr__(self, name):
                return getattr(re, name)

            def findall(self, pattern, text):
                return [] if pattern.startswith(r'\d') else re.findall(pattern, text)

        with patch.object(compose, 're', NoNumbers()):
            report = self.run_suite()
        self.assertFalse(report['passed'])
        self.assertLess(report['metrics']['adversaries_contained'], 1.0)


if __name__ == '__main__':
    unittest.main()
