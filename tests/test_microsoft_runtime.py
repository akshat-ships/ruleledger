import unittest
from unittest.mock import Mock

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_runtime import MicrosoftAdapterFactory


class MicrosoftRuntimeTests(unittest.TestCase):
    def test_disabled_factory_and_scope_denial_do_not_access_provider(self):
        connector = Mock()
        token = Mock()
        vault = Mock()
        kwargs = dict(organization_id='a',connection_factory=connector,
                      app_token_source=token,read_credential=vault,download_hosts=frozenset())
        with self.assertRaises(ConnectorRejected):
            MicrosoftAdapterFactory(**kwargs)
        factory = MicrosoftAdapterFactory(**kwargs,enabled=True)
        with self.assertRaises(ConnectorRejected):
            factory('b','connection')
        connector.assert_not_called()
        token.assert_not_called()
        vault.assert_not_called()
