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
