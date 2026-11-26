import unittest

from ruleledger.ingestion.connector_contract import ChangePage, ConnectorRejected, ResourceSnapshot


class ConnectorContractTests(unittest.TestCase):
    def test_snapshot_contract(self):
        resource=ResourceSnapshot('doc','active','rev','text/plain',b'Synthetic policy',('staff',))
        self.assertEqual(ChangePage('next',(resource,)).resources,(resource,))
        for args in (('doc','active'),('doc','deleted','rev'),('doc','access_revoked',None,None,None,('staff',)),
                     ('doc','active','rev','text/plain',b'',()),('doc','active','rev','text/plain',b'content',('staff','staff'))):
            with self.subTest(args=args),self.assertRaises(ConnectorRejected):
                ResourceSnapshot(*args)
        with self.assertRaises(ConnectorRejected):
            ChangePage('next',(resource,resource))
        with self.assertRaises(ConnectorRejected):
            ChangePage('',())
