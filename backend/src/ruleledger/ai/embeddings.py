"""Explicit embedding contract; no live client initialization."""

import json
import math
from typing import Protocol

DIMENSIONS = 1024


class EmbeddingModel(Protocol):
    model_id: str
    def embed(self, text: str) -> tuple[float,...]: ...


def validated_vector(values):
    if not isinstance(values,(list,tuple)) or len(values)!=DIMENSIONS:
        raise ValueError('Invalid embedding dimensions')
    if any(type(v) not in (int,float) or abs(v)>1e20 or not math.isfinite(v) for v in values):
        raise ValueError('Invalid embedding values')
    norm = math.sqrt(sum(float(v)**2 for v in values))
    if not math.isfinite(norm) or norm<=1e-12:
        raise ValueError('Invalid embedding norm')
    return tuple(float(v)/norm for v in values)


def vector_parameter(values):
    return json.dumps(validated_vector(values),separators=(',',':'))


class BedrockEmbeddingModel:
    """Titan V2 opt-in adapter; deployment approval and retention remain external."""
    model_id = 'amazon.titan-embed-text-v2:0'

    def __init__(self,client, *, approved_models:frozenset[str],region:str,enabled=False):
        if not enabled or self.model_id not in approved_models or not region or client.meta.region_name!=region:
            raise ValueError('Embedding inference is not approved')
        self._client=client

    def embed(self,text):
        return self._embed(text)[0]

    def embed_with_usage(self,text):
        vector,tokens = self._embed(text)
        if type(tokens) is not int or tokens<0:
            raise ValueError('Invalid embedding usage')
        return vector,tokens

    def _embed(self,text):
        if not isinstance(text,str) or not text.strip() or len(text)>8000:
            raise ValueError('Embedding input limit')
        result=self._client.invoke_model(modelId=self.model_id,contentType='application/json',accept='application/json',
            body=json.dumps({'inputText':text,'dimensions':DIMENSIONS,'normalize':True}))
        body=result['body'].read(100_001)
        if len(body)>100_000:
            raise ValueError('Embedding response limit')
        data=json.loads(body)
        return validated_vector(data['embedding']),data.get('inputTextTokenCount')
