import unittest

from ruleledger.ai.gateway import ModelReply
from ruleledger.ai.governance import BudgetDenied, GovernedModel, ProviderFailure, Route, answer_models, bedrock_client


class Ledger:
    def __init__(self):
        self.events=[]
        self.deny=False

    def reserve(self,stage,route):
        if self.deny:
            raise BudgetDenied('denied')
        self.events.append(('reserve',stage,route.reservation))
        return 'ticket'

    def complete(self,ticket,route,inputs,outputs):
        self.events.append(('complete',route.cost(inputs,outputs)))
        return inputs>route.max_input_tokens or outputs>route.max_output_tokens

    def uncertain(self,ticket):
        self.events.append(('uncertain',ticket))


class Model:
    model_id='fixture'
    calls=0
    reply=ModelReply('[]',5,2)

    def complete(self,system,document):
        self.calls+=1
        if self.reply is None:
            raise RuntimeError('private payload')
        return self.reply


class GovernanceTests(unittest.TestCase):
    def setUp(self):
        self.ledger=Ledger()
        self.model=Model()
        self.route=Route('fixture',10,5,2,3)
        self.wrapped=GovernedModel(self.model,self.route,'generate',self.ledger)

    def test_reservation_and_actual_cost(self):
        self.assertEqual(self.wrapped.complete('system','sensitive synthetic data').text,'[]')
        self.assertEqual(self.ledger.events,[('reserve','generate',35),('complete',16)])

    def test_denial_precedes_inference(self):
        self.ledger.deny=True
        with self.assertRaises(BudgetDenied):
            self.wrapped.complete('system','question')
        self.assertEqual(self.model.calls,0)

    def test_uncertainty_and_overrun(self):
        self.model.reply=None
        with self.assertRaisesRegex(ProviderFailure,'^Inference failed$'):
            self.wrapped.complete('system','question')
        self.assertEqual(self.ledger.events[-1],('uncertain','ticket'))
        self.model.reply=ModelReply('[]',11,2)
        with self.assertRaises(BudgetDenied):
            self.wrapped.complete('system','question')

    def test_invalid_route_and_disabled_client(self):
        with self.assertRaises(BudgetDenied):
            GovernedModel(self.model,Route('other',10,5,2,3),'generate',self.ledger)
        with self.assertRaises(BudgetDenied):
            answer_models(ledger=self.ledger,approved_routes={},models={})
        with self.assertRaises(BudgetDenied):
            bedrock_client(None,region='synthetic')
