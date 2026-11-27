from datetime import date
import importlib.util
from types import SimpleNamespace
import unittest

from ruleledger.ai.bedrock_runtime import BedrockPolicy,build_bedrock_worker
from ruleledger.ai.governance import BudgetDenied,GovernedModel
from test_inference_governance import Ledger


def config():
    embedding='amazon.titan-embed-text-v2:0'
    generation='amazon.nova-micro-v1:0'
    verification='anthropic.claude-3-haiku-20240307-v1:0'
    def route(model,inputs=100,outputs=50):
        return dict(model_id=model,max_input_tokens=inputs,max_output_tokens=outputs,input_rate=2,output_rate=3 if outputs else 0)
    return dict(organization_id='a',account_id='000000000000',region='ap-south-1',task_role_name='synthetic-worker',
                approved_models=[embedding,generation,verification],price_valid_until='2026-12-31',
                routes=dict(embedding=route(embedding,8192,0),rerank=route(generation),generate=route(generation),verify=route(verification),extract=route(generation)))


class Client:
    meta=SimpleNamespace(region_name='ap-south-1')
    count=10
    counts=0
    calls=0
    def count_tokens(self,**args):
        self.counts+=1;self.count_args=args
        return {'inputTokens':self.count}
    def converse(self,**args):
        self.calls+=1;self.inference_args=args
        return {'stopReason':'end_turn','output':{'message':{'content':[{'text':'[]'}]}},'usage':{'inputTokens':10,'outputTokens':2}}


class BedrockRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.clock=[date(2026,11,27)]
        self.policy=BedrockPolicy(config(),today=lambda:self.clock[0]);self.client=Client()
        self.session=SimpleNamespace(get_credentials=lambda:SimpleNamespace(method='container-role'))
        self.identity=SimpleNamespace(get_caller_identity=lambda:{'Account':'000000000000','Arn':'arn:aws:sts::000000000000:assumed-role/synthetic-worker/session'})
    def build(self,**kwargs):
        return build_bedrock_worker(self.policy,**{**dict(session=self.session,connection_factory=lambda:None,enabled=True,
            identity_client=lambda *a:self.identity,runtime_client=lambda *a,**k:self.client),**kwargs})

    def test_scope_and_explicit_opt_in(self):
        with self.assertRaises(BudgetDenied):self.build(enabled=False)
        self.session.get_credentials=lambda:SimpleNamespace(method='env')
        with self.assertRaises(BudgetDenied):self.build()
        self.session.get_credentials=lambda:SimpleNamespace(method='container-role')
        self.identity.get_caller_identity=lambda:{'Account':'111111111111','Arn':'arn:aws:sts::111111111111:assumed-role/synthetic-worker/session'}
        with self.assertRaises(BudgetDenied):self.build()
        self.assertEqual(self.client.calls,0)

    def test_preflight_and_output_limit_through_budget_wrapper(self):
        worker=self.build();worker.validate('answer');worker.validate('ingestion')
        ledger=Ledger()
        model=GovernedModel(worker.answer_models['generate'],worker.answer_routes['generate'],'generate',ledger)
        self.assertEqual(model.complete('system','document').text,'[]')
        self.assertEqual(self.client.inference_args['inferenceConfig']['maxTokens'],50)
        self.assertEqual(self.client.count_args['input']['converse']['messages'],self.client.inference_args['messages'])
        self.client.count=101
        with self.assertRaises(BudgetDenied):model.complete('system','document')
        self.assertEqual(self.client.calls,1)
        self.assertEqual(ledger.events[-1],('uncertain','ticket'))
        ledger.deny=True
        with self.assertRaises(BudgetDenied):model.complete('system','document')
        self.assertEqual(self.client.counts,2)

    def test_expired_prices_stop_existing_worker(self):
        worker=self.build();self.clock[0]=date(2027,1,1)
        with self.assertRaises(BudgetDenied):worker.extraction_model.complete('system','document')
        self.assertEqual(self.client.counts,0)

    def test_no_cross_region_profile_or_underreserved_embedding(self):
        data=config();data['approved_models'].append('us.anthropic.claude-v1:0')
        with self.assertRaises(BudgetDenied):BedrockPolicy(data,today=lambda:self.clock[0])
        data=config();data['routes']['embedding']['max_input_tokens']=500
        with self.assertRaises(BudgetDenied):BedrockPolicy(data,today=lambda:self.clock[0])

    @unittest.skipUnless(importlib.util.find_spec('boto3'),'AWS SDK not installed')
    def test_pinned_sdk_contains_required_operations(self):
        import boto3
        from botocore.config import Config
        client=boto3.client('bedrock-runtime',region_name='ap-south-1',aws_access_key_id='synthetic',aws_secret_access_key='synthetic',
                            config=Config(ignore_configured_endpoint_urls=True))
        self.assertIn('CountTokens',client.meta.service_model.operation_names)
        self.assertIn('Converse',client.meta.service_model.operation_names)
