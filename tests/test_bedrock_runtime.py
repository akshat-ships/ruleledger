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

    def test_inference_profiles_only_inside_the_regions_geography(self):
        def policy(region,model):
            data=config();data['region']=region;data['approved_models'].append(model)
            return BedrockPolicy(data,today=lambda:self.clock[0])
        for region,model in (('us-east-1','us.anthropic.claude-sonnet-5-5'),('ap-southeast-1','apac.anthropic.claude-haiku-5-5'),
                             ('ap-south-1','in.anthropic.claude-sonnet-5'),('ap-south-2','in.anthropic.claude-haiku-4-5-20251001-v1:0'),
                             ('eu-west-1','eu.anthropic.claude-sonnet-4-5-20250929-v1:0'),('ap-northeast-1','jp.anthropic.claude-sonnet-5-5')):
            with self.subTest(model=model):
                self.assertIn(model,policy(region,model).approved_models)
        for region,model in (('ap-south-1','us.anthropic.claude-sonnet-5-5'),('us-east-1','global.anthropic.claude-sonnet-5-5'),
                             ('ap-south-1','jp.anthropic.claude-sonnet-5-5'),('us-east-1','us.meta.llama4-maverick-17b-instruct-v1:0'),
                             ('ap-south-1','apac.anthropic.claude-haiku-5-5'),  # in India, only profiles that stay in India (ADR-116)
                             ('us-east-1','in.anthropic.claude-sonnet-5'),('ap-southeast-1','in.anthropic.claude-sonnet-5'),
                             ('us-east-1','anthropic.claude-sonnet-5-5'),('us-east-1','us.anthropic.claude-sonnet-5-5:x')):
            with self.subTest(model=model),self.assertRaises(BudgetDenied):
                policy(region,model)

    def test_profile_models_never_call_count_tokens_and_bound_by_bytes(self):
        from ruleledger.ai.gateway import FRAMING_TOKENS,BedrockModel
        client=Client();client.meta=SimpleNamespace(region_name='us-east-1')
        model=BedrockModel(client,model_id='us.anthropic.claude-sonnet-5-5',approved_models=frozenset({'us.anthropic.claude-sonnet-5-5'}),
                           region='us-east-1',enabled=True,max_input_tokens=FRAMING_TOKENS+20)
        model.complete('sys','x'*17)  # 3 + 17 bytes + framing: exactly the ceiling
        self.assertEqual((client.counts,client.calls),(0,1))
        with self.assertRaises(BudgetDenied):model.complete('sys','é'*9)  # 18 bytes, one over: refused before any call
        self.assertEqual((client.counts,client.calls),(0,1))

    def test_india_profiles_skip_count_tokens_like_every_profile(self):
        from ruleledger.ai.gateway import _PROFILE
        self.assertTrue(_PROFILE.match('in.anthropic.claude-sonnet-5'))
        self.assertFalse(_PROFILE.match('amazon.titan-embed-text-v2:0'))

    def test_the_mumbai_example_is_valid_once_filled_in(self):
        import json
        from pathlib import Path
        data=json.loads((Path(__file__).resolve().parents[1]/'infrastructure/aws-staging/bedrock-policy.ap-south-1.example.json').read_text())
        with self.assertRaisesRegex(BudgetDenied,'Invalid AWS workload scope'):BedrockPolicy(dict(data),today=lambda:self.clock[0])
        data.update(organization_id='org',account_id='123456789012')
        with self.assertRaisesRegex(BudgetDenied,'pricing review expired'):BedrockPolicy(dict(data),today=lambda:self.clock[0])
        data['price_valid_until']='2026-12-31'
        self.assertEqual(BedrockPolicy(data,today=lambda:self.clock[0]).region,'ap-south-1')

    def test_no_underreserved_embedding(self):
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
