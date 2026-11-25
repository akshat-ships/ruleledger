"""Provider-independent text inference contract and opt-in Bedrock adapter."""

from dataclasses import dataclass
from typing import Protocol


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


class BedrockModel:
    """Injected, explicitly approved Bedrock runtime client; no fallback provider.

    Model/region permission is necessary but not sufficient for customer policy.
    Deployment must separately guarantee endpoint, credentials and retention.
    """

    def __init__(self, client, *, model_id: str, approved_models: frozenset[str], region: str,
                 enabled: bool = False):
        if not enabled or model_id not in approved_models or not region or client.meta.region_name != region:
            raise InferenceRejected('Inference is not approved')
        self.model_id = model_id
        self._client = client

    def complete(self, system: str, document: str) -> ModelReply:
        if len(document) > 50_000:
            raise InferenceRejected('Inference input limit')
        result = self._client.converse(modelId=self.model_id,
            system=[{'text':system}], messages=[{'role':'user','content':[{'text':document}]}],
            inferenceConfig={'maxTokens':2048,'temperature':0})
        if result.get('stopReason') != 'end_turn':
            raise InferenceRejected('Model did not complete normally')
        content = result['output']['message']['content']
        if len(content) != 1 or 'text' not in content[0]:
            raise InferenceRejected('Unexpected model response')
        usage = result['usage']
        return ModelReply(content[0]['text'],usage['inputTokens'],usage['outputTokens'])
