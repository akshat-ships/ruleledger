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
