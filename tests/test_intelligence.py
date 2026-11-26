import unittest

from ruleledger.domain.intelligence import compare_statements, normalize_label, rank_labels, suggest_topic
from test_extraction import FixtureModel


class IntelligenceTests(unittest.TestCase):
    def test_normalized_labels_and_rank(self):
        self.assertEqual(normalize_label('  Payment-Limit  '),'payment limit')
        hints = rank_labels('payment limit increased', [('a','Payment limit'),('b','Payment date'),('c','Attendance')])
        self.assertEqual([h.claim_id for h in hints],['a','b'])

    def test_model_schema_suggestion(self):
        model = FixtureModel({'topic':'Admissions','label':'Application deadline'})
        self.assertEqual(suggest_topic(model,'Deadline is November 30','Deadline is November 30'),('Admissions','Application deadline'))
        with self.assertRaises(ValueError):
            suggest_topic(FixtureModel({'topic':'Admissions','label':'Deadline','approved':True}),'Deadline','Deadline')

    def test_advisory_comparison(self):
        self.assertEqual(compare_statements(None,'A','A'),'equivalent')
        self.assertEqual(compare_statements(None,'A','B'),'unclear')
        self.assertEqual(compare_statements(FixtureModel({'relation':'contradictory'}),'Deadline Monday','Deadline Tuesday'),'contradictory')
        with self.assertRaises(ValueError):
            compare_statements(FixtureModel({'relation':'publish'}),'A','B')
