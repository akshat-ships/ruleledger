from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
import unittest
from uuid import uuid4

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_access import ApprovedEmployee, DelegatedCredential
from ruleledger.persistence.microsoft_consent import ConsentBroker, ConsentReceipt, Registration


class ConsentContractTests(unittest.TestCase):
    def setUp(self):
        self.reg = Registration('org','workspace','request',str(uuid4()),'drive',str(uuid4()),'issuer')
        self.employee = ApprovedEmployee('employee',str(uuid4()))
        self.read = Mock()
        self.broker = ConsentBroker(registration=self.reg,connection_factory=Mock(),read_credential=self.read,enabled=True)

    def test_receipt_validates_reference_and_expiry(self):
        receipt=ConsentReceipt(self.reg,self.employee,str(uuid4()),datetime.now(timezone.utc)+timedelta(minutes=5))
        for changes in ({'credential_ref':'invalid'},{'expires_at':datetime.now()}):
            with self.assertRaises(ConnectorRejected):
                replace(receipt,**changes)

    def test_missing_consent_does_not_read_vault(self):
        self.broker._current=Mock(return_value=None)
        self.assertIsNone(self.broker.credential(self.employee))
        self.read.assert_not_called()

    def test_credential_binding_and_generation_fence(self):
        ref=str(uuid4())
        token=DelegatedCredential(self.reg.tenant_id,self.employee.object_id,self.employee.subject,'synthetic-token')
        self.read.return_value=token
        self.broker._current=Mock(side_effect=[(ref,0),(ref,1)])
        self.assertIsNone(self.broker.credential(self.employee))
        self.broker._current=Mock(side_effect=[(ref,1),(ref,1)])
        self.assertEqual(self.broker.credential(self.employee),token)
        self.read.return_value=replace(token,tenant_id=str(uuid4()))
        self.broker._current=Mock(return_value=(ref,1))
        self.assertIsNone(self.broker.credential(self.employee))
