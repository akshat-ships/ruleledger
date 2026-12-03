"""Drill helpers (M9b). The drills themselves run in .github/workflows/drills.yml against a real stack."""

from pathlib import Path
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'ops/drills'), str(ROOT / 'evaluation')]


class DrillHelperTests(unittest.TestCase):
    def test_question_pool_comes_from_the_suite_with_expected_statements(self):
        from ruleledger_drills.drills import questions
        suite = json.loads((ROOT / 'evaluation/suites/halden.json').read_text())
        pool = questions(suite)
        statements = {v['statement'] for r in suite['rules'].values() for v in r['versions']}
        self.assertGreaterEqual(len(pool), 15)
        self.assertTrue(all(q['expected'] in statements for q in pool))
        self.assertTrue(any(q['context'] == {'client': 'Orion Retail'} for q in pool))
        self.assertTrue(any(q['valid_at'].startswith('2025-09-01') for q in pool))  # dated questions keep their date

    def test_percentile(self):
        from ruleledger_drills.drills import percentile
        self.assertIsNone(percentile([], 95))
        self.assertEqual(percentile([3, 1, 2], 50), 2)
        self.assertEqual(percentile(list(range(1, 101)), 95), 95)

    def test_drills_refuse_non_drill_databases(self):
        from ruleledger_drills.stack import create_database
        with self.assertRaises(ValueError):
            create_database('postgresql://localhost/postgres', 'ruleledger_production')


if __name__ == '__main__':
    unittest.main()
