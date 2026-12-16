"""Explicit ECS workload identity and priced, region-bound Bedrock worker routes."""

from datetime import UTC,date,datetime
import json
import os
from pathlib import Path
import re

from ruleledger.ai.embeddings import BedrockEmbeddingModel
from ruleledger.ai.gateway import BedrockModel
from ruleledger.ai.governance import BudgetDenied,Route,bedrock_client
from ruleledger.worker import WorkerConfig,postgres_factory
from ruleledger.ingestion.ocr import ocr_from_env


STAGES=('embedding','rerank','generate','verify','extract')
# Direct foundation IDs, or an Anthropic geographic inference profile (newer Claude models are served only through
# one). A profile's geography must contain the deployment region, so processing stays in that geography; `global.`
# profiles route anywhere and are refused (ADR-111). A deployment in India (Mumbai or Hyderabad) takes only `in.`
# profiles, which route between those two regions; `apac.` would let prompts be processed outside India (ADR-116).
DIRECT_ID=re.compile(r'(?:amazon|anthropic|cohere|meta|mistral|ai21|deepseek|openai|qwen)\.[a-z0-9][a-z0-9.-]*:[0-9]+')
PROFILE_ID=re.compile(r'(us|eu|apac|jp|in)\.anthropic\.[a-z0-9][a-z0-9.-]*(?::[0-9]+)?')
_GEOGRAPHY={'us':('us-',),'eu':('eu-',),'apac':('ap-',),'jp':('ap-northeast-1','ap-northeast-3'),'in':('ap-south-1','ap-south-2')}
INDIA=('ap-south-1','ap-south-2')


def model_allowed(model_id,region):
    if DIRECT_ID.fullmatch(model_id):
        return True
    profile=PROFILE_ID.fullmatch(model_id)
    if not profile or not region.startswith(_GEOGRAPHY[profile.group(1)]):
        return False
    return profile.group(1)=='in' or region not in INDIA  # in India, only profiles that stay in India


class BedrockPolicy:
    def __init__(self,config,*,today=lambda:datetime.now(UTC).date()):
        required={'organization_id','account_id','region','task_role_name','approved_models','routes','price_valid_until'}
        if not isinstance(config,dict) or set(config)!=required:
            raise BudgetDenied('Invalid Bedrock deployment policy')
        self.organization_id=config['organization_id'];self.account_id=config['account_id'];self.region=config['region'];self.role_name=config['task_role_name']
        if (not isinstance(self.organization_id,str) or not self.organization_id.strip() or len(self.organization_id)>512
                or not isinstance(self.account_id,str) or not re.fullmatch('[0-9]{12}',self.account_id)
                or not isinstance(self.region,str) or not re.fullmatch('[a-z]{2}-[a-z]+-[0-9]+',self.region) or self.region.startswith('cn-')
                or not isinstance(self.role_name,str) or not re.fullmatch('[A-Za-z0-9+=,.@_-]{1,64}',self.role_name)):
            raise BudgetDenied('Invalid AWS workload scope')
        models=config['approved_models']
        if not isinstance(models,list) or not models or any(not isinstance(m,str) or not model_allowed(m,self.region) for m in models) or len(set(models))!=len(models):
            raise BudgetDenied('Approved models must be direct foundation IDs or an in-geography inference profile')
        self.approved_models=frozenset(models)
        routes=config['routes']
        if not isinstance(routes,dict) or set(routes)!=set(STAGES):
            raise BudgetDenied('Explicit route required for every stage')
        try:
            self.routes={stage:Route(**value) for stage,value in routes.items()}
            self.price_valid_until=date.fromisoformat(config['price_valid_until'])
        except (TypeError,ValueError):
            raise BudgetDenied('Invalid priced route') from None
        self._today=today
        self.check_price()
        for stage,route in self.routes.items():
            if route.model_id not in self.approved_models:
                raise BudgetDenied('Unapproved model route')
            if stage=='embedding':
                if route.model_id!=BedrockEmbeddingModel.model_id or route.max_input_tokens!=8192 or route.max_output_tokens!=0 or route.output_rate!=0:
                    raise BudgetDenied('Embedding route must reserve full Titan V2 input ceiling')
            elif not 1<=route.max_output_tokens<=2048 or route.max_input_tokens>100000 or route.model_id==BedrockEmbeddingModel.model_id:
                raise BudgetDenied('Unsupported text route ceiling')
        if self.routes['generate'].model_id==self.routes['verify'].model_id:
            raise BudgetDenied('Independent verifier required')

    def check_price(self):
        if self._today()>self.price_valid_until:
            raise BudgetDenied('Model pricing review expired')


def _identity_client(session,region):
    from botocore.config import Config
    return session.client('sts',region_name=region,config=Config(connect_timeout=5,read_timeout=10,
        retries={'mode':'standard','total_max_attempts':1},ignore_configured_endpoint_urls=True))


def build_bedrock_worker(policy,*,session,connection_factory,enabled=False,identity_client=_identity_client,runtime_client=bedrock_client,object_store=None):
    """Only explicit startup performs STS verification; no customer input is sent there."""
    if enabled is not True or not isinstance(policy,BedrockPolicy):
        raise BudgetDenied('Live Bedrock worker disabled')
    policy.check_price()
    try:
        credentials=session.get_credentials()
        if getattr(credentials,'method',None)!='container-role':
            raise BudgetDenied('ECS workload credentials required')
        identity=identity_client(session,policy.region).get_caller_identity()
        prefix=f'arn:aws:sts::{policy.account_id}:assumed-role/{policy.role_name}/'
        if identity.get('Account')!=policy.account_id or not isinstance(identity.get('Arn'),str) or not identity['Arn'].startswith(prefix):
            raise BudgetDenied('AWS account or task role mismatch')
    except BudgetDenied:
        raise
    except Exception:
        raise BudgetDenied('AWS workload identity unavailable') from None
    client=runtime_client(session,region=policy.region,enabled=True)
    models={stage:(BedrockEmbeddingModel(client,approved_models=policy.approved_models,region=policy.region,enabled=True,before_call=policy.check_price)
                   if stage=='embedding' else BedrockModel(client,model_id=route.model_id,approved_models=policy.approved_models,region=policy.region,
                   enabled=True,max_input_tokens=route.max_input_tokens,max_output_tokens=route.max_output_tokens,before_call=policy.check_price))
            for stage,route in policy.routes.items()}
    return WorkerConfig(organization_id=policy.organization_id,connection_factory=connection_factory,
        extraction_route=policy.routes['extract'],extraction_model=models['extract'],
        answer_routes={s:policy.routes[s] for s in STAGES if s!='extract'},answer_models={s:models[s] for s in STAGES if s!='extract'},object_store=object_store,
        ocr=ocr_from_env())


def build_worker():
    """Trusted deployment factory for ingestion or answer lanes; disabled by default."""
    if os.environ.get('RULELEDGER_LIVE_BEDROCK')!='1':
        raise BudgetDenied('Live Bedrock worker disabled')
    config=json.loads(Path(os.environ['RULELEDGER_AWS_WORKER_POLICY_FILE']).read_text())
    policy=BedrockPolicy(config)
    database_url=Path(os.environ['RULELEDGER_WORKER_DATABASE_URL_FILE']).read_text().strip()
    if not database_url:
        raise BudgetDenied('Worker database unavailable')
    import boto3
    return build_bedrock_worker(policy,session=boto3.Session(region_name=policy.region),
        connection_factory=postgres_factory(database_url,policy.organization_id),enabled=True)
