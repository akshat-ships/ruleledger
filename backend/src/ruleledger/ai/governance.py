"""Explicit trusted model routing and conservative per-call cost reservations."""

from dataclasses import dataclass


class BudgetDenied(RuntimeError):
    pass


class ProviderFailure(RuntimeError):
    pass


class QuotaReached(BudgetDenied):
    """The monthly AI spending limit is reached: nothing is retried until it is raised or the month turns."""


class RateLimited(BudgetDenied):
    """The per-minute call limit is reached: the work waits and tries again."""


@dataclass(frozen=True, slots=True)
class Route:
    model_id: str
    max_input_tokens: int
    max_output_tokens: int
    input_rate: int  # USD nanodollars per token, configured, not a price quote
    output_rate: int

    def __post_init__(self):
        if not isinstance(self.model_id,str) or not self.model_id.strip():
            raise ValueError('Model ID required')
        for field in (self.max_input_tokens,self.max_output_tokens,self.input_rate,self.output_rate):
            if type(field) is not int or not 0<=field<=1_000_000:
                raise ValueError('Invalid route limit')
        if not self.max_input_tokens or not self.input_rate or (self.max_output_tokens and not self.output_rate):
            raise ValueError('Missing route ceiling or price')

    @property
    def reservation(self):
        return self.max_input_tokens*self.input_rate+self.max_output_tokens*self.output_rate

    def cost(self, input_tokens, output_tokens):
        if any(type(x) is not int or not 0<=x<=1_000_000 for x in (input_tokens,output_tokens)):
            raise ValueError('Invalid usage')
        return input_tokens*self.input_rate+output_tokens*self.output_rate


class GovernedModel:
    def __init__(self, model, route, stage, ledger):
        if model.model_id != route.model_id or stage not in ('embedding','rerank','generate','verify','extract'):
            raise BudgetDenied('Unapproved model route')
        if (stage=='embedding') != (route.max_output_tokens==0):
            raise BudgetDenied('Invalid model stage')
        self.model_id, self._model, self._route, self._stage, self._ledger = model.model_id,model,route,stage,ledger

    def _invoke(self, operation):
        ticket = self._ledger.reserve(self._stage,self._route)
        try:
            result, inputs, outputs = operation()
            self._route.cost(inputs,outputs)
        except BudgetDenied:
            self._ledger.uncertain(ticket)
            raise
        except Exception:
            self._ledger.uncertain(ticket)
            raise ProviderFailure('Inference failed') from None
        overrun = self._ledger.complete(ticket,self._route,inputs,outputs)
        if overrun:
            raise BudgetDenied('Inference exceeded reservation')
        return result

    def complete(self, system, document):
        if self._stage=='embedding':
            raise BudgetDenied('Wrong model stage')
        def operation():
            reply = self._model.complete(system,document)
            return reply,reply.input_tokens,reply.output_tokens
        return self._invoke(operation)

    def embed(self, text):
        if self._stage!='embedding':
            raise BudgetDenied('Wrong model stage')
        def operation():
            vector, tokens = self._model.embed_with_usage(text)
            return vector,tokens,0
        return self._invoke(operation)


def answer_models(*, ledger, approved_routes, models):
    """No provider fallback; all four stages must be explicitly configured."""
    stages = ('embedding','rerank','generate','verify')
    if set(approved_routes)!=set(stages) or set(models)!=set(stages):
        raise BudgetDenied('Incomplete answer model routes')
    if approved_routes['generate'].model_id==approved_routes['verify'].model_id:
        raise BudgetDenied('Independent verifier required')
    return {name:GovernedModel(models[stage],approved_routes[stage],stage,ledger)
            for name,stage in zip(('embedding','reranker','generator','verifier'),stages)}


def bedrock_client(session, *, region, enabled=False):
    """Explicit deployment opt-in; SDK retries disabled to avoid hidden calls."""
    if not enabled or not region:
        raise BudgetDenied('Bedrock disabled')
    from botocore.config import Config
    return session.client('bedrock-runtime',region_name=region,
                          config=Config(connect_timeout=5,read_timeout=45,
                                        retries={'mode':'standard','total_max_attempts':1},ignore_configured_endpoint_urls=True))
