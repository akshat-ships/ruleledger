"""Priced Microsoft Foundry worker routes, limited to US Data Zone Standard deployments (ADR-127).

The policy names one Foundry resource, its Azure region, the deployments the workers may call, a priced route per
stage and a price review date. It refuses anything that could send customer text outside the United States:
a Global Standard deployment (processed anywhere), a resource outside a US region, or a model that Foundry does not
offer on Data Zone Standard (US). The data plane cannot prove a deployment's type, so the operator's setup step
(`ops/azure/foundry_check.py`) reads every deployment from Azure and refuses to write secrets unless each one is
DataZoneStandard; the policy records the same statement so a misconfigured file fails at load, not at call time.
"""

from datetime import UTC, date, datetime

from ruleledger.ai.foundry import EMBEDDING_MODEL, RESOURCE, FoundryClaudeModel, FoundryEmbeddingModel
from ruleledger.ai.governance import BudgetDenied, Route

STAGES = ('embedding', 'rerank', 'generate', 'verify', 'extract')
DEPLOYMENT_TYPE = 'DataZoneStandard'
# Azure regions in the US data zone that can host a Foundry resource.
US_REGIONS = frozenset({'eastus', 'eastus2', 'centralus', 'northcentralus', 'southcentralus', 'westcentralus',
                        'westus', 'westus2', 'westus3'})
# Models Foundry offers on Data Zone Standard (US) that this product is built and evaluated for. A deployment's name
# must equal its model name, so a stored embedding's model ID always names the model that made it.
CLAUDE_MODELS = frozenset({'claude-sonnet-5-5', 'claude-haiku-5-5', 'claude-opus-5-5'})
MODELS = CLAUDE_MODELS | {EMBEDDING_MODEL}
PROCESSING = ('Microsoft Foundry, US Data Zone Standard (models hosted on Azure). Prompts and outputs are processed '
              'in the United States; Anthropic is the processor for Claude, Microsoft for embeddings.')


class FoundryPolicy:
    def __init__(self, config, *, today=lambda: datetime.now(UTC).date()):
        required = {'organization_id', 'resource', 'location', 'deployment_type', 'approved_models', 'routes',
                    'price_valid_until'}
        if not isinstance(config, dict) or set(config) != required:
            raise BudgetDenied('Invalid Foundry deployment policy')
        self.organization_id, self.resource, self.location = config['organization_id'], config['resource'], config['location']
        if (not isinstance(self.organization_id, str) or not self.organization_id.strip() or len(self.organization_id) > 512
                or not isinstance(self.resource, str) or not RESOURCE.fullmatch(self.resource)):
            raise BudgetDenied('Invalid Foundry workload scope')
        if self.location not in US_REGIONS:
            raise BudgetDenied('The Foundry resource must be in a US region (US Data Zone)')
        if config['deployment_type'] != DEPLOYMENT_TYPE:
            raise BudgetDenied('Only Data Zone Standard deployments keep processing in the United States')
        self.deployment_type = DEPLOYMENT_TYPE
        models = config['approved_models']
        if (not isinstance(models, list) or not models or len(set(models)) != len(models)
                or any(not isinstance(m, str) or m not in MODELS for m in models)):
            raise BudgetDenied('Approved models must be US Data Zone deployments named after their model')
        self.approved_models = frozenset(models)
        routes = config['routes']
        if not isinstance(routes, dict) or set(routes) != set(STAGES):
            raise BudgetDenied('Explicit route required for every stage')
        try:
            self.routes = {stage: Route(**value) for stage, value in routes.items()}
            self.price_valid_until = date.fromisoformat(config['price_valid_until'])
        except (TypeError, ValueError):
            raise BudgetDenied('Invalid priced route') from None
        self._today = today
        self.check_price()
        for stage, route in self.routes.items():
            if route.model_id not in self.approved_models:
                raise BudgetDenied('Unapproved model route')
            if stage == 'embedding':
                if route.model_id != EMBEDDING_MODEL or route.max_input_tokens != 8191 or route.max_output_tokens != 0 or route.output_rate != 0:
                    raise BudgetDenied('Embedding route must reserve the full text-embedding-3-large input ceiling')
            elif route.model_id not in CLAUDE_MODELS or not 1 <= route.max_output_tokens <= 2048 or route.max_input_tokens > 100000:
                raise BudgetDenied('Unsupported text route ceiling')
        if self.routes['generate'].model_id == self.routes['verify'].model_id:
            raise BudgetDenied('Independent verifier required')

    @property
    def processing(self):
        return f'{PROCESSING} Resource {self.resource} ({self.location}).'

    def check_price(self):
        if self._today() > self.price_valid_until:
            raise BudgetDenied('Model pricing review expired')


def foundry_models(policy, *, api_key, transport=None, retry_throttled=0):
    """One raw model per stage; governance wraps them (`answer_models`, `GovernedModel`)."""
    extra = {'transport': transport} if transport is not None else {}
    common = dict(resource=policy.resource, approved_deployments=policy.approved_models, api_key=api_key, enabled=True,
                  before_call=policy.check_price, retry_throttled=retry_throttled, **extra)
    return {stage: (FoundryEmbeddingModel(**common) if stage == 'embedding' else
                    FoundryClaudeModel(deployment=route.model_id, max_input_tokens=route.max_input_tokens,
                                       max_output_tokens=route.max_output_tokens, **common))
            for stage, route in policy.routes.items()}


def build_foundry_worker(policy, *, api_key, connection_factory, enabled=False, object_store=None, transport=None):
    """The ingestion and answer workers on Foundry; no fallback to any other provider."""
    from ruleledger.ingestion.ocr import ocr_from_env
    from ruleledger.worker import WorkerConfig
    if enabled is not True or not isinstance(policy, FoundryPolicy):
        raise BudgetDenied('Live Foundry worker disabled')
    policy.check_price()
    models = foundry_models(policy, api_key=api_key, transport=transport)
    return WorkerConfig(organization_id=policy.organization_id, connection_factory=connection_factory,
        extraction_route=policy.routes['extract'], extraction_model=models['extract'],
        answer_routes={s: policy.routes[s] for s in STAGES if s != 'extract'},
        answer_models={s: models[s] for s in STAGES if s != 'extract'}, object_store=object_store, ocr=ocr_from_env())
