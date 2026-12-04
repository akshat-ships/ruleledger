"""Factories the drill's API and worker processes load. Synthetic only: no cloud, no real models.

The stack directory (RULELEDGER_DRILL_DIR) holds the database URLs of the least-privilege roles and the token
public key, written by stack.py. Models are the evaluation's scripted models, with an optional delay per call
(RULELEDGER_DRILL_MODEL_DELAY seconds) standing in for provider latency.
"""

import json
import os
from pathlib import Path
import time

from ruleledger.ai.gateway import ModelReply
from ruleledger.ai.governance import Route

ORG, WORKSPACE = 'drill', 'ops'
ISSUER, AUDIENCE = 'https://drill.invalid', 'ruleledger-drill'


def _dir():
    if os.environ.get('RULELEDGER_DRILL') != '1':
        raise RuntimeError('Drill runtime must be explicitly enabled')
    return Path(os.environ['RULELEDGER_DRILL_DIR'])


def _delay():
    seconds = float(os.environ.get('RULELEDGER_DRILL_MODEL_DELAY', '0'))
    if seconds:
        time.sleep(seconds)


class Delayed:
    """Wraps a scripted model: same answers, provider-like latency, token counts for metering."""

    def __init__(self, inner):
        self.inner, self.model_id = inner, inner.model_id

    def complete(self, system, document):
        _delay()
        reply = self.inner.complete(system, document)
        return ModelReply(reply.text, len(document) // 4 + 1, len(reply.text) // 4 + 1)

    def embed_with_usage(self, text):
        _delay()
        return self.inner.embed(text), len(text) // 4 + 1


class Extractor:
    """Proposes the first block that states a rule, quoting it exactly (the extraction contract)."""
    model_id = 'drill-extract-v1'

    def complete(self, system, document):
        _delay()
        blocks = json.loads(document)
        found = [b for b in blocks if ' must ' in b['content']][:1]
        result = [dict(kind='rule', statement=b['content'], locator=b['locator'], quote=b['content'], effective_date_hint=None) for b in found]
        return ModelReply(json.dumps(result), len(document) // 4 + 1, 50)


def create_app():
    from ruleledger.api.config import Settings
    from ruleledger.api.main import create_app as build
    from ruleledger.observability import configure_logging
    configure_logging()
    root = _dir()
    urls = json.loads((root / 'database.json').read_text())
    return build(Settings(ORG, ISSUER, AUDIENCE, (root / 'public.pem').read_text(), urls['read'], urls['answer'],
                          urls['governance'], urls['release'], True))


def build_worker():
    from ruleledger.worker import WorkerConfig, postgres_factory
    from ruleledger_eval.models import Generator, HashEmbedding, Reranker, Verifier
    root = _dir()
    models = {'embedding': Delayed(HashEmbedding()), 'rerank': Delayed(Reranker()), 'generate': Delayed(Generator()), 'verify': Delayed(Verifier())}
    routes = {stage: Route(m.model_id, 4000, 0 if stage == 'embedding' else 400, 1, 0 if stage == 'embedding' else 1)
              for stage, m in models.items()}
    extractor = Extractor()
    return WorkerConfig(ORG, postgres_factory((root / 'worker.txt').read_text(), ORG), lambda *_: None,
                        Route(extractor.model_id, 8000, 400, 1, 1), extractor, routes, models)
