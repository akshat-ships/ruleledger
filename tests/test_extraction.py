from dataclasses import dataclass
import json
from types import SimpleNamespace
import unittest

from ruleledger.ai.gateway import BedrockModel, InferenceRejected, ModelReply
from ruleledger.ingestion.blocks import Block
from ruleledger.ingestion.extraction import ExtractionRejected, extract_proposals


@dataclass
class FixtureModel:
    rows: list
    model_id: str = 'synthetic-fixture-v1'
    calls: int = 0

    def complete(self, system, document):
        self.calls += 1
        return ModelReply(json.dumps(self.rows),10,10)


class ExtractionTests(unittest.TestCase):
    def setUp(self):
        self.blocks = (Block(0,'paragraph','line:1','Deadline is November 30.'),)
        self.row = dict(kind='rule',statement='Deadline is November 30.',locator='line:1',
                        quote='Deadline is November 30.',effective_date_hint=None)

    def test_grounded_proposal_preserves_unknown_date(self):
        proposals = extract_proposals(FixtureModel([self.row,self.row]),self.blocks)
        self.assertEqual(len(proposals),1)
        self.assertIsNone(proposals[0].effective_date_hint)

    def test_invalid_schema_or_quote_rejected(self):
        for row in ({**self.row,'quote':'Not in evidence'}, {**self.row,'locator':'line:2'},
                    {**self.row,'effective_date_hint':'tomorrow'}, {**self.row,'approved':True}):
            with self.subTest(row=row), self.assertRaises(ExtractionRejected):
                extract_proposals(FixtureModel([row]),self.blocks)

    def test_bedrock_policy_and_contract(self):
        class Client:
            meta = SimpleNamespace(region_name='ap-south-1')
            def converse(self, **kwargs):
                self.request = kwargs
                return {'stopReason':'end_turn','output':{'message':{'content':[{'text':'[]'}]}},
                        'usage':{'inputTokens':5,'outputTokens':1}}
        client = Client()
        settings = dict(model_id='approved-model',approved_models=frozenset({'approved-model'}),region='ap-south-1')
        with self.assertRaises(InferenceRejected):
            BedrockModel(client,**settings)
        with self.assertRaises(InferenceRejected):
            BedrockModel(client,**{**settings,'region':'other-region'},enabled=True)
        model = BedrockModel(client,**settings,enabled=True)
        self.assertEqual(extract_proposals(model,self.blocks),())
        self.assertEqual(client.request['modelId'],'approved-model')
