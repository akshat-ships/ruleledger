"""Entity name normalization and similarity (no database)."""

import unittest

from ruleledger.domain.entities import normalize_name, similarity


class EntityNameTests(unittest.TestCase):
    def test_normalization_ignores_legal_suffixes(self):
        self.assertEqual(normalize_name('Northwind Infra Pvt. Ltd.'), 'northwind infra')
        self.assertEqual(normalize_name('NORTHWIND INFRA PRIVATE LIMITED'), 'northwind infra')
        self.assertEqual(normalize_name('Tata Steel & Co'), 'tata steel')
        self.assertEqual(normalize_name('Reinforcement steel'), 'reinforcement steel')
        for bad in ('', 'Pvt Ltd', None, 'x' * 300):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize_name(bad)

    def test_similarity_suggests_but_distinguishes(self):
        self.assertEqual(similarity('Northwind Infra Ltd', 'northwind infra'), 1.0)
        self.assertGreaterEqual(similarity('Northwind Infra', 'Northwind Infrastructure'), 0.85)
        self.assertLess(similarity('Northwind Infra', 'Northwind Retail'), 0.85)
        self.assertLess(similarity('Acme', 'Apex'), 0.85)


if __name__ == '__main__':
    unittest.main()
