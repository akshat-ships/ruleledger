"""Live Bedrock models for the evaluation harness, built the way production builds them (ADR-112).

Runs from your own machine with your own AWS credentials, on request only; never in CI (AGENTS.md). The models come
from a worker policy file (the same one the staging workers use: models, routes, prices, price review date,
inference-profile geography), and every call goes through the production governed path (`answer_models`,
`GovernedModel`) with a spending cap instead of the database ledger. The report records what the run cost.
"""

from dataclasses import dataclass, field
import json
from pathlib import Path

from ruleledger.ai.governance import BudgetDenied, GovernedModel, answer_models

NANO = 1_000_000_000


@dataclass
class CappedLedger:
    """Reserves each call's ceiling before it is sent and settles to its actual cost; refuses past the cap."""
    cap: int
    spent: int = 0
    reserved: int = 0
    calls: dict = field(default_factory=dict)
    _open: dict = field(default_factory=dict)
    _next: int = 0

    def reserve(self, stage, route):
        if self.spent + self.reserved + route.reservation > self.cap:
            raise BudgetDenied('Evaluation spending cap reached')
        self._next += 1
        ticket = self._next
        self._open[ticket] = (stage, route.reservation)
        self.reserved += route.reservation
        return ticket

    def _close(self, ticket, charge, inputs=0, outputs=0):
        stage, reservation = self._open.pop(ticket)
        self.reserved -= reservation
        self.spent += charge
        row = self.calls.setdefault(stage, {'calls': 0, 'input_tokens': 0, 'output_tokens': 0, 'uncertain': 0})
        row['calls'] += 1
        row['input_tokens'] += inputs
        row['output_tokens'] += outputs
        return row

    def complete(self, ticket, route, inputs, outputs):
        cost = route.cost(inputs, outputs)
        overrun = inputs > route.max_input_tokens or outputs > route.max_output_tokens or cost > route.reservation
        self._close(ticket, max(cost, route.reservation) if overrun else cost, inputs, outputs)
        return overrun

    def uncertain(self, ticket):
        # A failed or unclear call is charged at its full reservation: the bill may include it.
        _, reservation = self._open[ticket]
        self._close(ticket, reservation)['uncertain'] += 1

    def summary(self) -> dict:
        return {'spent_usd': round(self.spent / NANO, 4), 'cap_usd': round(self.cap / NANO, 2), 'by_stage': self.calls}


def load_policy(path):
    """The worker policy file; account and role names are not checked here (no ECS identity on your machine)."""
    from ruleledger.ai.bedrock_runtime import BedrockPolicy
    config = json.loads(Path(path).expanduser().read_text())
    config.setdefault('organization_id', 'evaluation')
    if not str(config.get('account_id', '')).isdigit():
        config['account_id'] = '000000000000'
    config.setdefault('task_role_name', 'evaluation')
    return BedrockPolicy(config)


def bedrock_models(policy, *, client=None):
    """One Bedrock model per stage, as `build_bedrock_worker` makes them."""
    from ruleledger.ai.embeddings import BedrockEmbeddingModel
    from ruleledger.ai.gateway import BedrockModel
    if client is None:
        import boto3
        from botocore.config import Config
        # Evaluation only: retry throttling, or one throttled call would score as a wrong answer. Throttled
        # requests are not billed.
        client = boto3.Session(region_name=policy.region).client('bedrock-runtime', region_name=policy.region,
            config=Config(connect_timeout=5, read_timeout=60, retries={'mode': 'adaptive', 'total_max_attempts': 4}))
    return {stage: (BedrockEmbeddingModel(client, approved_models=policy.approved_models, region=policy.region, enabled=True,
                                          before_call=policy.check_price) if stage == 'embedding' else
                    BedrockModel(client, model_id=route.model_id, approved_models=policy.approved_models, region=policy.region,
                                 enabled=True, max_input_tokens=route.max_input_tokens, max_output_tokens=route.max_output_tokens,
                                 before_call=policy.check_price))
            for stage, route in policy.routes.items()}


def live(policy_path, *, max_usd, client=None):
    """(answer models for `run_suite`, extraction model for `run_capture`, ledger, label)."""
    if not 0 < max_usd <= 200:
        raise ValueError('--max-usd must be between 0 and 200')
    policy = load_policy(policy_path)
    ledger = CappedLedger(cap=int(max_usd * NANO))
    raw = bedrock_models(policy, client=client)
    routes = {stage: policy.routes[stage] for stage in ('embedding', 'rerank', 'generate', 'verify')}
    answer = answer_models(ledger=ledger, approved_routes=routes, models={s: raw[s] for s in routes})
    extract = GovernedModel(raw['extract'], policy.routes['extract'], 'extract', ledger)
    label = 'live (' + ', '.join(f"{s}={policy.routes[s].model_id}" for s in ('generate', 'verify', 'extract')) + ')'
    return answer, extract, ledger, label


def live_foundry(policy_path, *, max_usd, api_key=None, transport=None):
    """Foundry twin of live() (ADR-127): the same governed routes and capped ledger, US Data Zone deployments only.

    The resource's API key is asked for without echoing it (never an environment variable or a file). Throttled calls
    wait and retry a few times, as the Bedrock evaluation client does; production never retries.
    """
    import getpass
    from ruleledger.ai.foundry_runtime import FoundryPolicy, foundry_models
    if not 0 < max_usd <= 200:
        raise ValueError('--max-usd must be between 0 and 200')
    config = json.loads(Path(policy_path).expanduser().read_text())
    config.setdefault('organization_id', 'evaluation')
    policy = FoundryPolicy(config)
    ledger = CappedLedger(cap=int(max_usd * NANO))
    key = api_key or getpass.getpass(f"Foundry API key for {policy.resource} (not shown): ")
    raw = foundry_models(policy, api_key=key, transport=transport, retry_throttled=3)
    routes = {stage: policy.routes[stage] for stage in ('embedding', 'rerank', 'generate', 'verify')}
    answer = answer_models(ledger=ledger, approved_routes=routes, models={s: raw[s] for s in routes})
    extract = GovernedModel(raw['extract'], policy.routes['extract'], 'extract', ledger)
    label = ('live foundry (' + ', '.join(f"{s}={policy.routes[s].model_id}" for s in ('generate', 'verify', 'extract'))
             + f', {policy.location} US Data Zone)')
    return answer, extract, ledger, label
