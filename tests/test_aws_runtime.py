import json
import os
import unittest
from unittest.mock import patch

from ruleledger.aws_runtime import configuration


class RuntimeConfigurationTests(unittest.TestCase):
    def test_disabled_by_default(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'not approved'):
                configuration('api')

    def test_wrong_lane_rejected(self):
        with patch.dict(os.environ, {'RULELEDGER_AWS_RUNTIME':'1', 'RULELEDGER_LANE':'answer'}, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'not approved'):
                configuration('api')

    def test_secret_matches_scope_and_consumed(self):
        config = {'organization_id':'org', 'database_host':'example.ap-south-1.rds.amazonaws.com'}
        env = {'RULELEDGER_AWS_RUNTIME':'1','RULELEDGER_LANE':'api','RULELEDGER_ORGANIZATION_ID':'org',
               'RULELEDGER_DATABASE_HOST':config['database_host'],'RULELEDGER_RUNTIME_SECRET':json.dumps(config)}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(configuration('api'), config)
            self.assertNotIn('RULELEDGER_RUNTIME_SECRET', os.environ)
        env['RULELEDGER_ORGANIZATION_ID'] = 'different'
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'Invalid runtime configuration'):
                configuration('api')


try:
    import psycopg  # noqa: F401  (the offline job runs without database drivers)
except ImportError:
    psycopg = None


@unittest.skipIf(psycopg is None, 'psycopg not installed')
class DatabaseUrlTests(unittest.TestCase):
    def test_ca_written_once_privately_and_reused_by_every_role(self):
        from psycopg.conninfo import conninfo_to_dict
        from ruleledger import aws_runtime
        ca = '-----BEGIN CERTIFICATE-----\nTESTONLY\n-----END CERTIFICATE-----\n'
        config = {'database_host': 'db.ap-south-1.rds.amazonaws.com', 'rds_ca_pem': ca,
                  'passwords': {'api': 'p1', 'worker': 'p2'}}
        with patch.dict(os.environ, {'AWS_REGION': 'ap-south-1'}), patch.dict(aws_runtime._CA_FILES, clear=True):
            first = conninfo_to_dict(aws_runtime.database_url(config, 'api', 'ruleledger_api'))['sslrootcert']
            second = conninfo_to_dict(aws_runtime.database_url(config, 'worker', 'ruleledger_worker'))['sslrootcert']
            self.assertEqual(first, second)
            self.assertEqual(os.stat(first).st_mode & 0o777, 0o600)
            with open(first) as file:
                self.assertEqual(file.read(), ca)


@unittest.skipIf(psycopg is None, 'psycopg not installed')
class ApiSettingsTests(unittest.TestCase):
    """The AWS API wires every role it is given, keeps a feature off when its role is absent, and signs in with Entra."""
    TENANT = '11111111-2222-3333-4444-555555555555'

    def config(self, **extra):
        return {'organization_id': 'org', 'database_host': 'db.ap-south-1.rds.amazonaws.com',
                'rds_ca_pem': '-----BEGIN CERTIFICATE-----\nTESTONLY\n-----END CERTIFICATE-----\n',
                'issuer': f'https://login.microsoftonline.com/{self.TENANT}/v2.0', 'audience': 'api-client-id',
                'entra_tenant_id': self.TENANT, 'entra_scope': 'access_as_user',
                'passwords': {'read': 'a', 'answer': 'b', 'governance': 'c'}, **extra}

    def settings(self, config):
        from psycopg.conninfo import conninfo_to_dict
        from ruleledger import aws_runtime
        with patch.dict(os.environ, {'AWS_REGION': 'ap-south-1'}), patch.dict(aws_runtime._CA_FILES, clear=True):
            s = aws_runtime.api_settings(config)
        user = lambda url: conninfo_to_dict(url)['user'] if url else None  # noqa: E731
        return s, user

    def test_the_deployed_api_answers_teams_only_when_its_secret_says_so(self):
        from ruleledger import aws_runtime
        teams = {'bot_app_id': 'bbbbbbbb-0000-0000-0000-000000000003', 'tenant_id': self.TENANT, 'bot_secret': 'not-a-real-secret',
                 'service_hosts': ['smba.trafficmanager.net'], 'workspace_id': 'ap'}
        for secret, expected in ((None, False), (teams, True)):
            config = self.config(**({'teams': secret} if secret else {}))
            with self.subTest(teams=expected), patch.object(aws_runtime, 'configuration', return_value=config), \
                    patch.dict(os.environ, {'AWS_REGION': 'ap-south-1'}), patch.dict(aws_runtime._CA_FILES, clear=True), \
                    patch('ruleledger.api.main.create_app') as create:
                aws_runtime.create_app()
            self.assertEqual(create.call_args.kwargs['teams_binding'] is not None, expected)
            self.assertEqual(create.call_args.args[0].teams_bot_app_id, teams['bot_app_id'] if expected else None)
        with patch.object(aws_runtime, 'configuration', return_value=self.config(teams={'bot_app_id': 'x'})), \
                patch.dict(os.environ, {'AWS_REGION': 'ap-south-1'}), self.assertRaises(RuntimeError):
            aws_runtime.create_app()

    def test_core_roles_only_keep_uploads_admin_and_scim_off(self):
        s, user = self.settings(self.config())
        self.assertEqual((user(s.database_url), user(s.answer_database_url), user(s.governance_database_url)),
                         ('rl_api_read', 'rl_api_answer', 'rl_governance'))
        self.assertEqual((s.release_database_url, s.administration_database_url, s.scim_database_url, s.enable_binary_uploads),
                         (None, None, None, False))
        self.assertEqual((s.entra_tenant_id, s.entra_scope), (self.TENANT, 'access_as_user'))

    def test_each_provisioned_role_turns_its_feature_on_with_its_own_login(self):
        config = self.config(scim_token_sha256='a' * 64)
        config['passwords'].update(release='d', administration='e', scim='f')
        s, user = self.settings(config)
        self.assertEqual((user(s.release_database_url), user(s.administration_database_url), user(s.scim_database_url)),
                         ('rl_release', 'rl_administration', 'rl_scim'))
        self.assertTrue(s.enable_binary_uploads)
        self.assertEqual(s.scim_token_sha256, 'a' * 64)

    def test_a_scim_token_without_its_role_is_ignored_and_bad_config_fails_closed(self):
        s, _ = self.settings(self.config(scim_token_sha256='a' * 64))
        self.assertIsNone(s.scim_token_sha256)
        with self.assertRaises(RuntimeError):
            self.settings(self.config(passwords=['read', 'answer']))
        broken = self.config()
        broken['passwords']['release'] = ''
        with self.assertRaises(RuntimeError):
            self.settings(broken)

    def test_screening_lane_is_its_own_configuration(self):
        from ruleledger import aws_runtime
        config = {'organization_id': 'org', 'database_host': 'db.ap-south-1.rds.amazonaws.com'}
        env = {'RULELEDGER_AWS_RUNTIME': '1', 'RULELEDGER_LANE': 'api', 'RULELEDGER_ORGANIZATION_ID': 'org',
               'RULELEDGER_DATABASE_HOST': config['database_host'], 'RULELEDGER_RUNTIME_SECRET': json.dumps(config)}
        with patch.dict(os.environ, env, clear=True), self.assertRaisesRegex(RuntimeError, 'not approved for this lane'):
            aws_runtime.run_screening()
