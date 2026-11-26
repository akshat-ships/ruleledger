import json
import unittest

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_access import ApprovedEmployee,DelegatedCredential,MicrosoftEffectiveAccess
from ruleledger.ingestion.microsoft_transport import HttpResult
from test_microsoft_transport import Request,TENANT,BASE,DEST


OBJECT='33333333-3333-4333-8333-333333333333'
SECOND='44444444-4444-4444-8444-444444444444'


def obj(value):
    return HttpResult(200,json.dumps(value).encode())


META={'id':'doc','parentReference':{'driveId':'drive1'},'file':{'mimeType':'text/plain'},'eTag':'v1','size':4}


class Broker:
    def credential(self,employee):
        return DelegatedCredential(TENANT,employee.object_id,employee.subject,'synthetic-delegated-token')


class MicrosoftAccessTests(unittest.TestCase):
    def resolver(self,req,employees=None,broker=None):
        return MicrosoftEffectiveAccess(tenant_id=TENANT,drive_id='drive1',employees=employees or (ApprovedEmployee('staff',OBJECT),),
            broker=broker or Broker(),download_hosts=frozenset({'example.sharepoint.com'}),enabled=True,request=req)

    def test_delegated_content_proof(self):
        req=Request(obj({'id':OBJECT}),obj(META),HttpResult(302,location=DEST),HttpResult(200,b'Rule'),obj(META))
        access=self.resolver(req)
        self.assertEqual(access.subjects(drive_id='drive1',item_id='doc',etag='v1'),('staff',))
        self.assertEqual(req.calls[0][1],'https://graph.microsoft.com/v1.0/me?$select=id')
        self.assertEqual(req.calls[1][1],BASE+'/items/doc')
        self.assertNotIn('Authorization',req.calls[3][2]['headers'])

    def test_denial_and_wrong_identity_never_grant(self):
        for replies in ((HttpResult(403),),(obj({'id':SECOND}),),(obj({'id':OBJECT}),obj(META),HttpResult(403)),
                        (obj({'id':OBJECT}),obj(META),HttpResult(200,b'Rule'),obj({**META,'eTag':'v2'}))):
            req=Request(*replies)
            self.assertEqual(self.resolver(req).subjects(drive_id='drive1',item_id='doc',etag='v1'),())

    def test_individual_checks_do_not_infer_group_access(self):
        employees=(ApprovedEmployee('staff',OBJECT),ApprovedEmployee('other',SECOND))
        req=Request(obj({'id':OBJECT}),obj(META),HttpResult(200,b'Rule'),obj(META),obj({'id':SECOND}),HttpResult(403))
        self.assertEqual(self.resolver(req,employees).subjects(drive_id='drive1',item_id='doc',etag='v1'),('staff',))

    def test_wrong_tenant_and_collection(self):
        class WrongBroker:
            def credential(self,e):
                return DelegatedCredential(SECOND,e.object_id,e.subject,'synthetic-delegated-token')
        req=Request()
        access=self.resolver(req,broker=WrongBroker())
        self.assertEqual(access.subjects(drive_id='drive1',item_id='doc',etag='v1'),())
        with self.assertRaises(ConnectorRejected):
            access.subjects(drive_id='drive2',item_id='doc',etag='v1')
        self.assertEqual(req.calls,[])
