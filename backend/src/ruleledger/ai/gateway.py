"""Provider-independent text inference contract and opt-in Bedrock adapter."""

import re
from dataclasses import dataclass
from typing import Protocol
from ruleledger.ai.governance import BudgetDenied
from ruleledger.ai.redaction import redact


@dataclass(frozen=True, slots=True)
class ModelReply:
    text: str
    input_tokens: int
    output_tokens: int


class TextModel(Protocol):
    model_id: str
    def complete(self, system: str, document: str) -> ModelReply: ...


class InferenceRejected(ValueError):
    pass


# Bedrock's CountTokens is not offered for models served only through an inference profile (ADR-111). For those the
# ceiling check uses the UTF-8 length: a byte-level token never covers less than one byte, so it cannot undercount.
_PROFILE=re.compile(r'(?:us|eu|apac|jp|in|global)\.')
FRAMING_TOKENS=256


def counts_on_runtime(model_id):
    return not _PROFILE.match(model_id)


def byte_bound(system,document):
    return len(system.encode())+len(document.encode())+FRAMING_TOKENS


class BedrockModel:
    """Injected, explicitly approved Bedrock runtime client; no fallback provider.

    Model/region permission is necessary but not sufficient for customer policy.
    Deployment must separately guarantee endpoint, credentials and retention.
    """

    def __init__(self, client, *, model_id: str, approved_models: frozenset[str], region: str,
                 enabled: bool = False,max_input_tokens=None,max_output_tokens=2048,before_call=lambda:None):
        if not enabled or model_id not in approved_models or not region or client.meta.region_name != region:
            raise InferenceRejected('Inference is not approved')
        self.model_id = model_id
        self._client = client
        if type(max_output_tokens) is not int or not 1<=max_output_tokens<=2048 or (max_input_tokens is not None and (type(max_input_tokens) is not int or max_input_tokens<1)):
            raise InferenceRejected('Invalid model token ceiling')
        self._max_input,self._max_output,self._before_call=max_input_tokens,max_output_tokens,before_call

    def complete(self, system: str, document: str) -> ModelReply:
        if not isinstance(system,str) or not isinstance(document,str) or len(system)>10_000 or len(document) > 50_000:
            raise InferenceRejected('Inference input limit')
        self._before_call()
        # Provider egress: no caller can send identifiers, even if it skipped its own redaction.
        system,document=redact(system),redact(document)
        message=dict(system=[{'text':system}],messages=[{'role':'user','content':[{'text':document}]}])
        if self._max_input is not None:
            count=(self._client.count_tokens(modelId=self.model_id,input={'converse':message}).get('inputTokens') if counts_on_runtime(self.model_id)
                   else byte_bound(system,document))
            if type(count) is not int or not 0<count<=self._max_input:
                raise BudgetDenied('Input token ceiling exceeded or unavailable')
        self._before_call()
        result = self._client.converse(modelId=self.model_id,**message,
            inferenceConfig={'maxTokens':self._max_output,'temperature':0})
        if result.get('stopReason') != 'end_turn':
            raise InferenceRejected('Model did not complete normally')
        content = result['output']['message']['content']
        if len(content) != 1 or 'text' not in content[0]:
            raise InferenceRejected('Unexpected model response')
        usage = result['usage']
        return ModelReply(content[0]['text'],usage['inputTokens'],usage['outputTokens'])
