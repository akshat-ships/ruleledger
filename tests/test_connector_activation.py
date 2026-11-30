from dataclasses import replace
from datetime import datetime, timezone
import unittest
from uuid import uuid4

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_access import ApprovedEmployee
from ruleledger.persistence.connector_activation import ActivationProof, activate


class ActivationContractTests(unittest.TestCase):
    def setUp(self):
        self.proof = ActivationProof(
            'org', 'workspace', 'request', 'drive', str(uuid4()), str(uuid4()),
            'https://identity.example', (ApprovedEmployee('employee', str(uuid4())),),
            datetime.now(timezone.utc),
        )

    def test_proof_rejects_invalid_cohort_and_identifiers(self):
        employee = self.proof.employees[0]
        for changes in (
            {'tenant_id': 'invalid'}, {'broker_registration_id': 'invalid'},
            {'employees': ()}, {'employees': (employee, employee)},
            {'employees': (employee, ApprovedEmployee('other', employee.object_id))},
            {'verified_at': datetime.now()},
        ):
            with self.subTest(changes=changes), self.assertRaises(ConnectorRejected):
                replace(self.proof, **changes)

    def test_disabled_activation_does_not_access_database_or_broker(self):
        def verify(*args):
            self.fail('Broker must not be called when disabled')
        with self.assertRaisesRegex(ConnectorRejected, 'Activation disabled'):
            activate(None, organization_id='org', workspace_id='workspace',
                     request_id='request', verify=verify, admin_subjects=('reviewer',))
