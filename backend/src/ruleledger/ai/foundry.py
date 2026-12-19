"""Opt-in Microsoft Foundry adapters: Claude through the Anthropic Messages API, and Azure OpenAI embeddings (ADR-127).

Same contract as the Bedrock adapters: explicit enablement, an approved-deployment allowlist, redaction at egress,
token ceilings, no fallback provider and no retries (the evaluation harness alone may wait out throttling). Every
deployment must be a US Data Zone Standard deployment on one Foundry resource; the policy (`foundry_runtime`) refuses
anything else at load, and `ops/azure/foundry_check.py` confirms it against Azure before secrets are written.

The API key is injected by the deployment secret; this module never reads it from disk and never logs it. Error
messages carry the HTTP status only, never a response body (a body can echo the prompt).
"""

import http.client
import json
import re
import ssl
import time

from ruleledger.ai.embeddings import DIMENSIONS, validated_vector
from ruleledger.ai.gateway import InferenceRejected, ModelReply, byte_bound
from ruleledger.ai.governance import BudgetDenied
from ruleledger.ai.redaction import redact

RESOURCE = re.compile(r'[a-z0-9][a-z0-9-]{1,62}')
DEPLOYMENT = re.compile(r'[a-z0-9][a-z0-9.-]{0,63}')
ANTHROPIC_VERSION = '2023-06-01'
MAX_RESPONSE = 1_000_000
EMBEDDING_MODEL = 'text-embedding-3-large'
THROTTLED = (429, 529)


def messages_url(resource):
    return f'https://{resource}.services.ai.azure.com/anthropic/v1/messages'


def embeddings_url(resource):
    return f'https://{resource}.openai.azure.com/openai/v1/embeddings'


def https_post(url, headers, body, timeout):
    """One TLS-verified POST: no redirects, proxies, decompression or retries. Returns (status, body)."""
    host, _, path = url.removeprefix('https://').partition('/')
    conn = http.client.HTTPSConnection(host, timeout=timeout, context=ssl.create_default_context())
    try:
        conn.request('POST', '/' + path, body=body, headers={**headers, 'Accept-Encoding': 'identity'})
        with conn.getresponse() as response:
            if response.getheader('Content-Encoding', 'identity').lower() != 'identity':
                raise InferenceRejected('Unexpected response encoding')
            return response.status, response.read(MAX_RESPONSE + 1)
    finally:
        conn.close()


def _send(transport, url, headers, body, timeout, retry_throttled):
    for attempt in range(retry_throttled + 1):
        try:
            status, payload = transport(url, headers, body, timeout)
        except InferenceRejected:
            raise
        except Exception:
            raise InferenceRejected('Inference transport failed') from None
        if status not in THROTTLED or attempt == retry_throttled:
            break
        time.sleep(2 ** attempt * 2)  # evaluation only: throttled requests are not billed
    if status != 200:
        raise InferenceRejected(f'Inference request rejected: HTTP {status}')
    if not isinstance(payload, bytes) or len(payload) > MAX_RESPONSE:
        raise InferenceRejected('Inference response limit')
    try:
        data = json.loads(payload)
    except (ValueError, UnicodeError, RecursionError):
        raise InferenceRejected('Unexpected model response') from None
    if not isinstance(data, dict):
        raise InferenceRejected('Unexpected model response')
    return data


def _approved(resource, deployment, approved, api_key, enabled):
    if (enabled is not True or not isinstance(resource, str) or not RESOURCE.fullmatch(resource)
            or not isinstance(deployment, str) or not DEPLOYMENT.fullmatch(deployment) or deployment not in approved
            or not isinstance(api_key, str) or not api_key.strip()):
        raise InferenceRejected('Inference is not approved')


class FoundryClaudeModel:
    """One approved Claude deployment on a Foundry resource, called through the Anthropic Messages API.

    Claude on Foundry does not accept `temperature` (top_p is fixed at 0.99), so none is sent; extended thinking is
    turned off so the whole output budget goes to the answer.
    """

    def __init__(self, *, resource, deployment, approved_deployments, api_key, enabled=False, max_input_tokens=None,
                 max_output_tokens=2048, before_call=lambda: None, transport=https_post, timeout=90, retry_throttled=0):
        _approved(resource, deployment, approved_deployments, api_key, enabled)
        if (type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 2048
                or (max_input_tokens is not None and (type(max_input_tokens) is not int or max_input_tokens < 1))):
            raise InferenceRejected('Invalid model token ceiling')
        if type(retry_throttled) is not int or not 0 <= retry_throttled <= 4:
            raise InferenceRejected('Invalid retry setting')
        self.model_id = deployment
        self._url = messages_url(resource)
        self._key = api_key
        self._max_input, self._max_output = max_input_tokens, max_output_tokens
        self._before_call, self._transport, self._timeout, self._retry = before_call, transport, timeout, retry_throttled

    def __repr__(self):
        return f'FoundryClaudeModel({self.model_id!r})'

    def complete(self, system: str, document: str) -> ModelReply:
        if not isinstance(system, str) or not isinstance(document, str) or len(system) > 10_000 or len(document) > 50_000:
            raise InferenceRejected('Inference input limit')
        self._before_call()
        # Provider egress: no caller can send identifiers, even if it skipped its own redaction.
        system, document = redact(system), redact(document)
        # A byte-level bound never undercounts tokens, so no counting call is made (same rule as Bedrock profiles).
        if self._max_input is not None and byte_bound(system, document) > self._max_input:
            raise BudgetDenied('Input token ceiling exceeded or unavailable')
        self._before_call()
        body = json.dumps({'model': self.model_id, 'max_tokens': self._max_output, 'system': system,
                           'messages': [{'role': 'user', 'content': document}], 'thinking': {'type': 'disabled'}}).encode()
        headers = {'Content-Type': 'application/json', 'x-api-key': self._key, 'anthropic-version': ANTHROPIC_VERSION}
        data = _send(self._transport, self._url, headers, body, self._timeout, self._retry)
        if data.get('stop_reason') != 'end_turn':
            raise InferenceRejected('Model did not complete normally')
        content, usage = data.get('content'), data.get('usage')
        texts = [block for block in content if isinstance(block, dict) and block.get('type') == 'text'] if isinstance(content, list) else []
        if len(texts) != 1 or not isinstance(texts[0].get('text'), str) or len(texts) != len(content) or not isinstance(usage, dict):
            raise InferenceRejected('Unexpected model response')
        inputs, outputs = usage.get('input_tokens'), usage.get('output_tokens')
        if type(inputs) is not int or type(outputs) is not int or inputs < 0 or outputs < 0:
            raise InferenceRejected('Unexpected model usage')
        return ModelReply(texts[0]['text'], inputs, outputs)


class FoundryEmbeddingModel:
    """text-embedding-3-large on the same Foundry resource, shortened to the index's 1024 dimensions.

    Vectors are stored per model ID, so switching from Titan V2 adds a fresh set; the index job embeds every published
    rule again and the two sets are never compared with each other.
    """
    model_id = EMBEDDING_MODEL

    def __init__(self, *, resource, approved_deployments, api_key, enabled=False, before_call=lambda: None,
                 transport=https_post, timeout=30, retry_throttled=0):
        _approved(resource, self.model_id, approved_deployments, api_key, enabled)
        if type(retry_throttled) is not int or not 0 <= retry_throttled <= 4:
            raise ValueError('Invalid retry setting')
        self._url = embeddings_url(resource)
        self._key = api_key
        self._before_call, self._transport, self._timeout, self._retry = before_call, transport, timeout, retry_throttled

    def __repr__(self):
        return f'FoundryEmbeddingModel({self.model_id!r})'

    def embed(self, text):
        return self._embed(text)[0]

    def embed_with_usage(self, text):
        return self._embed(text)

    def _embed(self, text):
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise ValueError('Embedding input limit')
        self._before_call()
        body = json.dumps({'model': self.model_id, 'input': redact(text), 'dimensions': DIMENSIONS}).encode()
        data = _send(self._transport, self._url, {'Content-Type': 'application/json', 'api-key': self._key}, body,
                     self._timeout, self._retry)
        try:
            (item,) = data['data']
            vector, tokens = item['embedding'], data['usage']['prompt_tokens']
        except (KeyError, TypeError, ValueError):
            raise ValueError('Unexpected embedding response') from None
        if type(tokens) is not int or tokens < 0:
            raise ValueError('Invalid embedding usage')
        return validated_vector(vector), tokens
