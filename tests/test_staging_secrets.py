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
    policy = json.loads((ROOT / 'infrastructure/aws-staging/bedrock-policy.ap-south-1.example.json').read_text())
    policy.update(organization_id=config['organization_id'], account_id=config['account_id'], region=config['region'],
                  task_role_name=f'ruleledger-staging-{lane}-task', price_valid_until='2999-12-31')
    return policy


@unittest.skipUnless(importlib.util.find_spec('jwt'), 'API dependencies not installed')
class StagingSecretsTests(unittest.TestCase):
    def setUp(self):
        self.helper, self.config, self.client_secret = _helper(), _config(), uuid4().hex
        self.policies = {lane: _policy(self.config, lane) for lane in ('ingestion', 'answer')}

    def build(self, config=None, **kwargs):
        return self.helper.build(config or self.config, database_host='ruleledger-staging.abc.ap-south-1.rds.amazonaws.com',
                                 rds_ca_pem='-----BEGIN CERTIFICATE-----\nx\n', web_client_secret=self.client_secret,
                                 **{'policies': self.policies, **kwargs})

    def test_each_lane_gets_only_its_own_passwords_and_the_api_signs_in_with_entra(self):
        lanes, tfvars = self.build()
        self.assertEqual(set(lanes), {'api', 'ingestion', 'answer', 'migration', 'web', 'screening'})
        self.assertEqual(set(lanes['api']['passwords']), {'read', 'answer', 'governance', 'release', 'administration'})
        self.assertEqual(set(lanes['ingestion']['passwords']), {'ingestion'})
        self.assertEqual(set(lanes['screening']['passwords']), {'screening'})
        self.assertEqual(lanes['api']['issuer'], 'https://login.microsoftonline.com/11111111-2222-3333-4444-555555555555/v2.0')
        self.assertEqual(lanes['web']['RULELEDGER_API_SCOPE'], 'api://aaaaaaaa-0000-0000-0000-000000000001/access_as_user')
        self.assertEqual(lanes['migration']['tenant']['extraction_model_id'], 'in.anthropic.claude-sonnet-5')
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
        env = {'RULELEDGER_AWS_RUNTIME': '1', 'RULELEDGER_ORGANIZATION_ID': 'acme', 'AWS_REGION': 'ap-south-1',
               'RULELEDGER_DATABASE_HOST': 'ruleledger-staging.abc.ap-south-1.rds.amazonaws.com'}
        for lane in ('api', 'migration', 'ingestion'):
            with self.subTest(lane=lane), mock.patch.dict(os.environ, {**env, 'RULELEDGER_LANE': lane,
                                                                       'RULELEDGER_RUNTIME_SECRET': json.dumps(lanes[lane])}):
                self.assertEqual(aws_runtime.configuration(lane)['organization_id'], 'acme')

    def test_people_from_microsoft_add_the_scim_role_and_the_directory_app(self):
        import os
        from unittest import mock
        from ruleledger import aws_runtime
        self.config['features'] = {**self.config['features'], 'directory': True}
        with self.assertRaises(self.helper.ConfigRejected):
            self.build()  # no directory secret
        secret = uuid4().hex
        lanes, tfvars = self.build(directory_client_secret=secret)
        self.assertIn('scim', lanes['api']['passwords'])
        self.assertIn('rl_scim', lanes['migration']['role_passwords'])
        self.assertEqual((lanes['api']['directory_client_id'], lanes['api']['directory_sync_minutes']), ('aaaaaaaa-0000-0000-0000-000000000001', 60))
        self.assertNotIn(secret, json.dumps(tfvars))
        env = {'RULELEDGER_AWS_RUNTIME': '1', 'RULELEDGER_ORGANIZATION_ID': 'acme', 'AWS_REGION': 'ap-south-1', 'RULELEDGER_LANE': 'api',
               'RULELEDGER_DATABASE_HOST': 'ruleledger-staging.abc.ap-south-1.rds.amazonaws.com', 'RULELEDGER_RUNTIME_SECRET': json.dumps(lanes['api'])}
        with mock.patch.dict(os.environ, env), mock.patch.object(aws_runtime, '_ca_file', return_value='/dev/null'):
            settings = aws_runtime.api_settings(aws_runtime.configuration('api'))
        self.assertEqual((settings.directory_client_id, settings.directory_sync_minutes), ('aaaaaaaa-0000-0000-0000-000000000001', 60))
        self.assertIsNone(settings.scim_token_sha256)  # the SCIM endpoint stays off; only the sync writes people

    def test_the_teams_bot_reaches_the_api_and_the_answer_worker_only(self):
        import os
        from unittest import mock
        from ruleledger import aws_runtime
        from ruleledger.worker import WorkerConfig
        self.config['features'] = {**self.config['features'], 'teams': True, 'teams_meetings': True}
        with self.assertRaises(self.helper.ConfigRejected):
            self.build(teams_bot_secret='s')  # no bot app ID
        self.config['entra']['teams_bot_app_id'] = 'bbbbbbbb-0000-0000-0000-000000000003'
        with self.assertRaises(self.helper.ConfigRejected):
            self.build()  # no bot secret
        secret = uuid4().hex
        lanes, tfvars = self.build(teams_bot_secret=secret)
        self.assertTrue(tfvars['enable_teams'])
        self.assertNotIn(secret, json.dumps(tfvars))
        self.assertEqual([lane for lane in lanes if secret in json.dumps(lanes[lane])], ['api', 'answer'])
        self.assertEqual((lanes['answer']['teams']['answer_detail'], lanes['answer']['teams']['meetings'], lanes['answer']['teams']['app_url']),
                         ('link', True, 'https://staging.example.com'))
        env = {'RULELEDGER_AWS_RUNTIME': '1', 'RULELEDGER_ORGANIZATION_ID': 'acme', 'AWS_REGION': 'ap-south-1', 'RULELEDGER_LANE': 'api',
               'RULELEDGER_DATABASE_HOST': 'ruleledger-staging.abc.ap-south-1.rds.amazonaws.com', 'RULELEDGER_RUNTIME_SECRET': json.dumps(lanes['api'])}
        with mock.patch.dict(os.environ, env), mock.patch.object(aws_runtime, '_ca_file', return_value='/dev/null'):
            settings = aws_runtime.api_settings(aws_runtime.configuration('api'))
        self.assertEqual((settings.teams_bot_app_id, settings.teams_tenant_id, settings.teams_workspace_id, settings.teams_service_hosts),
                         ('bbbbbbbb-0000-0000-0000-000000000003', '11111111-2222-3333-4444-555555555555', 'ap', ('smba.trafficmanager.net',)))
        worker = aws_runtime.with_teams(WorkerConfig('acme', lambda: None), lanes['answer']['teams'])
        self.assertEqual((worker.teams_answer_detail, worker.app_url, worker.teams_tenant_id), ('link', 'https://staging.example.com', '11111111-2222-3333-4444-555555555555'))
        self.assertIsNotNone(worker.teams_client)
        self.assertIsNotNone(worker.meeting_reader)
        self.assertNotIn(secret, repr(worker))
        self.assertIsNone(aws_runtime.with_teams(WorkerConfig('acme', lambda: None), {**lanes['answer']['teams'], 'meetings': False}).meeting_reader)
        with self.assertRaises(RuntimeError):
            aws_runtime.with_teams(WorkerConfig('acme', lambda: None), {'bot_app_id': 'x'})  # a partial secret fails closed
        self.config['features']['teams_answer_detail'] = 'everything'
        with self.assertRaises(self.helper.ConfigRejected):
            self.build(teams_bot_secret=secret)

    def test_uploads_without_screening_are_refused(self):
        self.config['features'] = {'release': True, 'administration': False, 'screening': False}
        with self.assertRaises(self.helper.ConfigRejected):
            self.build()

    def test_foundry_workers_get_the_policy_and_key_and_no_bedrock_grants(self):
        """ADR-127: one Foundry policy for both workers, the key only in their secrets, no IAM model grants."""
        foundry = json.loads((ROOT / 'infrastructure/azure/foundry-policy.example.json').read_text())
        foundry.update(organization_id='acme', resource='acme-rl', price_valid_until='2999-12-31')
        config = {k: v for k, v in self.config.items() if k != 'bedrock_policies'}
        config['foundry'] = {'policy': '~/private/foundry-policy.json', 'resource_group': 'rl-us'}
        key = uuid4().hex
        lanes, tfvars = self.build(config, policies={'ingestion': foundry, 'answer': foundry}, foundry_api_key=key)
        for lane in ('ingestion', 'answer'):
            self.assertEqual((lanes[lane]['foundry_policy'], lanes[lane]['foundry_api_key']), (foundry, key))
            self.assertNotIn('bedrock_policy', lanes[lane])
        self.assertEqual((tfvars['model_provider'], tfvars['worker_model_ids']), ('foundry', {}))
        self.assertEqual(lanes['migration']['tenant']['extraction_model_id'], 'claude-sonnet-5-5')
        self.assertNotIn(key, json.dumps({k: v for k, v in lanes.items() if k not in ('ingestion', 'answer')}))
        self.assertNotIn(key, json.dumps(tfvars))
        self.assertEqual(self.build()[1]['model_provider'], 'bedrock')
        with self.assertRaises(self.helper.ConfigRejected):
            self.build(config, policies={'ingestion': foundry, 'answer': foundry})  # no key
        with self.assertRaises(self.helper.ConfigRejected):
            self.build({**config, 'bedrock_policies': self.config['bedrock_policies']}, policies={'ingestion': foundry, 'answer': foundry},
                       foundry_api_key=key)  # two providers
        with self.assertRaises(self.helper.ConfigRejected):
            self.build({**config, 'foundry': {'policy': 'x'}}, policies={'ingestion': foundry, 'answer': foundry}, foundry_api_key=key)


class PasswordTests(unittest.TestCase):
    def test_passwords_are_fresh_and_distinct(self):
        helper = _helper()
        first, second = helper.role_passwords({'release': True}), helper.role_passwords({'release': True})
        self.assertEqual(len(set(first.values())), len(first))
        self.assertFalse(set(first.values()) & set(second.values()))


if __name__ == '__main__':
    unittest.main()
