import unittest

from ruleledger.domain.answers import evidence_response, select_answer
from test_extraction import FixtureModel


class AnswerTests(unittest.TestCase):
    def setUp(self):
        self.hits = [{'version_id':'v1','statement':'Deadline is November 30.',
                      'evidence':[{'source_id':'policy','revision_id':'r1','locator':'line:3'}]}]

    def test_extracts_approved_statement_and_citation(self):
        result = select_answer(FixtureModel(['v1']),'What is the deadline?',self.hits)
        self.assertEqual(result['status'],'selected_evidence')
        self.assertEqual(result['statements'],self.hits)

    def test_unknown_or_duplicate_selection_abstains(self):
        for output in (['unknown'],['v1','v1'],{'answer':'unverified'},[]):
            with self.subTest(output=output):
                self.assertEqual(select_answer(FixtureModel(output),'Question?',self.hits)['status'],'abstained')

    def test_empty_evidence_does_not_call_model(self):
        model = FixtureModel(['v1'])
        self.assertEqual(select_answer(model,'Question?',[])['status'],'abstained')
        self.assertEqual(model.calls,0)
        self.assertEqual(evidence_response([]),{'status':'abstained','evidence':[]})
