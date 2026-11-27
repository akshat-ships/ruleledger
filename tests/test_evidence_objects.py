from base64 import b64encode
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
import unittest

from ruleledger.ingestion.evidence_objects import S3EvidenceStore,ObjectStorageError


class PreconditionFailed(Exception):
    response={'ResponseMetadata':{'HTTPStatusCode':412}}


class FixtureS3:
    meta=SimpleNamespace(region_name='ap-south-1')
    def __init__(self):
        self.objects={};self.puts=0;self.gets=0
    def put_object(self,**args):
        self.puts+=1;self.last_put=args
        if args['Key'] in self.objects:raise PreconditionFailed()
        self.objects[args['Key']]=args['Body']
        return {'VersionId':'v1','ChecksumSHA256':args['ChecksumSHA256']}
    def head_object(self,**args):
        data=self.objects[args['Key']]
        return {'VersionId':'v1','ContentLength':len(data),'ChecksumSHA256':b64encode(sha256(data).digest()).decode()}
    def get_object(self,**args):
        self.gets+=1;self.last_get=args
        data=self.objects[args['Key']]
        self.body=BytesIO(data)
        return {'VersionId':'v1','ContentLength':len(data),'Body':self.body}


class EvidenceObjectTests(unittest.TestCase):
    def setUp(self):
        self.client=FixtureS3()
        self.store=S3EvidenceStore(self.client,organization_id='a',bucket='synthetic-evidence',account_id='000000000000',region='ap-south-1',enabled=True)

    def test_conditional_versioned_write_and_integrity(self):
        ref=self.store.put('a','doc','rev',b'Rule')
        self.assertEqual(self.client.last_put['IfNoneMatch'],'*')
        self.assertEqual(self.client.last_put['ExpectedBucketOwner'],'000000000000')
        self.assertEqual(self.store.put('a','doc','rev',b'Rule'),ref)
        self.assertEqual(self.store.get('a','doc','rev',ref),b'Rule')
        self.assertEqual(self.client.last_get['VersionId'],'v1')
        self.assertTrue(self.client.body.closed)
        self.client.objects[ref.key]=b'Fake'
        with self.assertRaises(ObjectStorageError):self.store.get('a','doc','rev',ref)
        self.assertTrue(self.client.body.closed)

    def test_scope_and_opt_in(self):
        with self.assertRaises(ObjectStorageError):
            S3EvidenceStore(self.client,organization_id='a',bucket='synthetic-evidence',account_id='000000000000',region='ap-south-1')
        ref=self.store.put('a','doc','rev',b'Rule')
        with self.assertRaises(ObjectStorageError):self.store.get('b','doc','rev',ref)
        with self.assertRaises(ObjectStorageError):self.store.get('a','other','rev',ref)
        self.assertEqual(self.client.gets,0)
