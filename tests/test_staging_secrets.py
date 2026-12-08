"""The staging secrets helper builds exactly what each lane reads (ADR-111); no AWS calls."""

import importlib.util
import json
from pathlib import Path
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def _helper():
    spec = importlib.util.spec_from_file_location('staging_secrets', ROOT / 'ops/aws/staging_secrets.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _config():
    config = json.loads((ROOT / 'ops/aws/staging-config.example.json').read_text())
    config['entra'] = {'tenant_id': '11111111-2222-3333-4444-555555555555', 'api_client_id': 'aaaaaaaa-0000-0000-0000-000000000001',
                       'web_client_id': 'aaaaaaaa-0000-0000-0000-000000000002'}
    config['tenant']['owner_object_id'] = '66666666-7777-8888-9999-000000000000'
    return config


def _policy(config, lane):
    policy = json.loads((ROOT / 'infrastructure/aws-staging/bedrock-policy.us-east-1.example.json').read_text())
    policy.update(organization_id=config['organization_id'], account_id=config['account_id'], region=config['region'],
                  task_role_name=f'ruleledger-staging-{lane}-task', price_valid_until='2999-12-31')
    return policy


@unittest.skipUnless(importlib.util.find_spec('jwt'), 'API dependencies not installed')
class StagingSecretsTests(unittest.TestCase):
    def setUp(self):
        self.helper, self.config, self.client_secret = _helper(), _config(), uuid4().hex
        self.policies = {lane: _policy(self.config, lane) for lane in ('ingestion', 'answer')}

    def build(self, config=None, **kwargs):
        return self.helper.build(config or self.config, database_host='ruleledger-staging.abc.us-east-1.rds.amazonaws.com',
                                 rds_ca_pem='-----BEGIN CERTIFICATE-----\nx\n', web_client_secret=self.client_secret,
                                 policies=self.policies, **kwargs)

    def test_each_lane_gets_only_its_own_passwords_and_the_api_signs_in_with_entra(self):
        lanes, tfvars = self.build()
        self.assertEqual(set(lanes), {'api', 'ingestion', 'answer', 'migration', 'web', 'screening'})
        self.assertEqual(set(lanes['api']['passwords']), {'read', 'answer', 'governance', 'release', 'administration'})
        self.assertEqual(set(lanes['ingestion']['passwords']), {'ingestion'})
        self.assertEqual(set(lanes['screening']['passwords']), {'screening'})
        self.assertEqual(lanes['api']['issuer'], 'https://login.microsoftonline.com/11111111-2222-3333-4444-555555555555/v2.0')
        self.assertEqual(lanes['web']['RULELEDGER_API_SCOPE'], 'api://aaaaaaaa-0000-0000-0000-000000000001/access_as_user')
        self.assertEqual(lanes['migration']['tenant']['extraction_model_id'], 'us.anthropic.claude-sonnet-5-5')
        # The web lane's secret holds exactly the keys its task definition reads.
        runtime = (ROOT / 'infrastructure/aws-staging/runtime.tf').read_text()
        keys = json.loads(runtime.split('web_secret_keys = ')[1].split('\n')[0])
        self.assertEqual(set(lanes['web']), set(keys))
        self.assertTrue(tfvars['enable_upload_screening'])
        self.assertEqual(tfvars['worker_model_ids']['ingestion'], sorted(self.policies['ingestion']['approved_models']))
        self.assertNotIn(self.client_secret, json.dumps(tfvars))
        self.assertEqual(lanes['web']['AZURE_AD_CLIENT_SECRET'], self.client_secret)

    def test_the_api_and_migration_secrets_are_accepted_by_the_runtime(self):
        import os
        from unittest import mock
        from ruleledger import aws_runtime
        lanes, _ = self.build()
        env = {'RULELEDGER_AWS_RUNTIME': '1', 'RULELEDGER_ORGANIZATION_ID': 'acme', 'AWS_REGION': 'us-east-1',
               'RULELEDGER_DATABASE_HOST': 'ruleledger-staging.abc.us-east-1.rds.amazonaws.com'}
        for lane in ('api', 'migration', 'ingestion'):
            with self.subTest(lane=lane), mock.patch.dict(os.environ, {**env, 'RULELEDGER_LANE': lane,
                                                                       'RULELEDGER_RUNTIME_SECRET': json.dumps(lanes[lane])}):
                self.assertEqual(aws_runtime.configuration(lane)['organization_id'], 'acme')

    def test_uploads_without_screening_are_refused(self):
        self.config['features'] = {'release': True, 'administration': False, 'screening': False}
        with self.assertRaises(self.helper.ConfigRejected):
            self.build()


class PasswordTests(unittest.TestCase):
    def test_passwords_are_fresh_and_distinct(self):
        helper = _helper()
        first, second = helper.role_passwords({'release': True}), helper.role_passwords({'release': True})
        self.assertEqual(len(set(first.values())), len(first))
        self.assertFalse(set(first.values()) & set(second.values()))


if __name__ == '__main__':
    unittest.main()
