from io import BytesIO
import json
from types import SimpleNamespace
import unittest

from ruleledger.ai.embeddings import BedrockEmbeddingModel, DIMENSIONS, validated_vector
from ruleledger.domain.retrieval import fuse_rankings


def basis(index):
    vector=[0.0]*DIMENSIONS
    vector[index]=1.0
    return vector


class FixtureEmbedding:
    model_id='fixture-embedding-v1'
    calls=0
    def embed(self,text):
        self.calls+=1
        return basis(0) if 'deadline' in text.lower() else basis(1)


class HybridTests(unittest.TestCase):
    def test_vector_validation(self):
        self.assertEqual(validated_vector(basis(0))[0],1.0)
        for invalid in ([1], [0]*DIMENSIONS, [float('nan')]*DIMENSIONS):
            with self.assertRaises(ValueError):
                validated_vector(invalid)

    def test_rank_fusion_deduplicates(self):
        a,b,c=({'version_id':v} for v in 'abc')
        result=fuse_rankings([a,b],[c,b])
        self.assertEqual(result[0]['version_id'],'b')
        self.assertEqual(len(result),3)

    def test_bedrock_embedding_adapter_mock(self):
        class Client:
            meta=SimpleNamespace(region_name='ap-south-1')
            def invoke_model(self,**kwargs):
                self.request=kwargs
                return {'body':BytesIO(json.dumps({'embedding':basis(0),'inputTextTokenCount':7}).encode())}
        client=Client()
        policy=dict(approved_models=frozenset({BedrockEmbeddingModel.model_id}),region='ap-south-1')
        with self.assertRaises(ValueError):
            BedrockEmbeddingModel(client,**policy)
        model=BedrockEmbeddingModel(client,**policy,enabled=True)
        self.assertEqual(model.embed('Synthetic policy')[0],1.0)
        vector,tokens=model.embed_with_usage('Synthetic policy')
        self.assertEqual(vector[0],1.0)
        self.assertEqual(tokens,7)
        self.assertEqual(json.loads(client.request['body'])['dimensions'],DIMENSIONS)
