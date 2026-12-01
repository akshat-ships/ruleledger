import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_collection import verify_selected_collection, activation_verifier
from ruleledger.ingestion.microsoft_transport import HttpResult
from ruleledger.persistence.microsoft_consent import Registration


class CollectionVerificationTests(unittest.TestCase):
    def test_exact_collection_probe_never_downloads_documents(self):
        tenant=str(uuid4())
        reg=Registration('a','workspace','request',str(uuid4()),'drive',tenant,f'https://login.microsoftonline.com/{tenant}/v2.0')
        token=SimpleNamespace(tenant_id=tenant,token=lambda:'synthetic-token')
        root='https://graph.microsoft.com/v1.0/drives/drive/root/delta'
        request=Mock(return_value=HttpResult(200,json.dumps({'value':[],'@odata.deltaLink':root+'?token=synthetic'}).encode()))
        self.assertTrue(verify_selected_collection(reg,token_source=token,enabled=True,request=request))
        self.assertEqual(request.call_args.args,('GET',root+'?token=latest'))
        request.return_value=HttpResult(200,json.dumps({'value':[],'@odata.deltaLink':'https://example.test/other?token=synthetic'}).encode())
        with self.assertRaises(ConnectorRejected):
            verify_selected_collection(reg,token_source=token,enabled=True,request=request)
        request.reset_mock()
        verifier=activation_verifier(reg,connection_factory=Mock(),token_source=token,verify_policy=lambda r:False,enabled=True,request=request)
        with self.assertRaises(ConnectorRejected):
            verifier('a','workspace','request','drive')
        request.assert_not_called()
