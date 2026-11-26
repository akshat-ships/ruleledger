import json
import unittest
from urllib.parse import parse_qs
from unittest.mock import MagicMock,patch

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_drive import GraphError,MicrosoftDriveAdapter
from ruleledger.ingestion.microsoft_transport import EntraApplicationToken,HttpResult,MicrosoftGraphReader,https_request


TENANT='11111111-1111-4111-8111-111111111111'
APP='22222222-2222-4222-8222-222222222222'
BASE='https://graph.microsoft.com/v1.0/drives/drive1'
DEST='https://example.sharepoint.com/download?synthetic=token'


class Request:
    def __init__(self,*responses):
        self.responses=list(responses)
        self.calls=[]

    def __call__(self,method,url,**kwargs):
        self.calls.append((method,url,kwargs))
        result=self.responses.pop(0)
        if isinstance(result,Exception):
            raise result
        return result


class Token:
    def token(self):
        return 'synthetic-token'


def token_response(token='synthetic-token'):
    return HttpResult(200,json.dumps({'access_token':token,'expires_in':3600,'token_type':'Bearer'}).encode())


class MicrosoftTransportTests(unittest.TestCase):
    def test_tenant_token_cache_and_rotation(self):
        req=Request(token_response(),token_response('rotated-token'))
        clock=[0]
        source=EntraApplicationToken(tenant_id=TENANT,client_id=APP,secret_provider=lambda:'synthetic-secret',
                                     enabled=True,request=req,clock=lambda:clock[0])
        self.assertEqual(source.token(),'synthetic-token')
        self.assertEqual(source.token(),'synthetic-token')
        self.assertEqual(len(req.calls),1)
        method,url,kwargs=req.calls[0]
        self.assertEqual((method,url),('POST',f'https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token'))
        form=parse_qs(kwargs['body'].decode())
        self.assertEqual(form['scope'],['https://graph.microsoft.com/.default'])
        self.assertEqual(form['grant_type'],['client_credentials'])
        self.assertEqual(form['client_id'],[APP])
        clock[0]=3540
        self.assertEqual(source.token(),'rotated-token')
        self.assertEqual(len(req.calls),2)

    def test_explicit_opt_in_and_invalid_token(self):
        req=Request(token_response('invalid\r\nheader'))
        with self.assertRaises(ConnectorRejected):
            EntraApplicationToken(tenant_id=TENANT,client_id=APP,secret_provider=lambda:'secret',request=req)
        with self.assertRaises(ConnectorRejected):
            EntraApplicationToken(tenant_id='common',client_id=APP,secret_provider=lambda:'secret',enabled=True,request=req)
        source=EntraApplicationToken(tenant_id=TENANT,client_id=APP,secret_provider=lambda:'secret',enabled=True,request=req)
        with self.assertRaises(ConnectorRejected):
            source.token()

    def reader(self,request):
        return MicrosoftGraphReader(drive_id='drive1',token_source=Token(),download_hosts=frozenset({'example.sharepoint.com'}),enabled=True,request=request)

    def test_download_credential_separation_and_byte_limit(self):
        req=Request(HttpResult(302,location=DEST),HttpResult(200,b'Rule'))
        self.assertEqual(self.reader(req).download(BASE+'/items/doc/content',max_bytes=4),b'Rule')
        self.assertEqual(req.calls[0][2]['headers']['Authorization'],'Bearer synthetic-token')
        self.assertNotIn('Authorization',req.calls[1][2]['headers'])
        self.assertEqual(req.calls[1][1],DEST)
        self.assertEqual(req.calls[1][2]['max_bytes'],4)

    def test_unapproved_redirect_and_no_second_redirect(self):
        req=Request(HttpResult(302,location='https://other.sharepoint.com/download?synthetic=token'))
        with self.assertRaises(ConnectorRejected):
            self.reader(req).download(BASE+'/items/doc/content',max_bytes=4)
        self.assertEqual(len(req.calls),1)
        req=Request(HttpResult(302,location=DEST),HttpResult(302,location=DEST))
        with self.assertRaises(GraphError):
            self.reader(req).download(BASE+'/items/doc/content',max_bytes=4)
        self.assertEqual(len(req.calls),2)

    def test_scope_and_json_bounds(self):
        req=Request(HttpResult(200,b'{"value":[]}'))
        reader=self.reader(req)
        for url in (BASE.replace('drive1','drive2')+'/items/doc',BASE+'/items/..',BASE+'/items/doc/content',BASE+'/items/doc?select=secret',BASE.replace('https:','http:')+'/items/doc'):
            with self.subTest(url=url),self.assertRaises(ConnectorRejected):
                reader.get_json(url)
        self.assertEqual(req.calls,[])
        self.assertEqual(reader.get_json(BASE+'/root/delta?token=opaque'),{'value':[]})
        req=Request(HttpResult(200,b'x'*5))
        with self.assertRaises(ConnectorRejected):
            self.reader(req).download(BASE+'/items/doc/content',max_bytes=4)

    def test_low_level_transport_bounds_and_tls(self):
        with patch('ruleledger.ingestion.microsoft_transport.http.client.HTTPSConnection') as factory:
            conn=factory.return_value
            response=MagicMock()
            conn.getresponse.return_value.__enter__.return_value=response
            response.status=200
            response.getheader.side_effect=lambda name,default=None: 'identity' if name=='Content-Encoding' else None
            response.read.return_value=b'12345'
            with self.assertRaises(ConnectorRejected):
                https_request('GET',DEST,headers={},max_bytes=4)
            response.read.assert_called_once_with(5)
            self.assertEqual(factory.call_args.kwargs['context'].verify_mode,2)
            conn.close.assert_called_once()

    def test_sensitive_failure_is_sanitized(self):
        req=Request(RuntimeError('synthetic-secret'))
        with self.assertRaisesRegex(ConnectorRejected,'^HTTPS request unavailable$'):
            self.reader(req).get_json(BASE+'/items/doc')
        self.assertNotIn('synthetic-secret',repr(HttpResult(200,b'synthetic-secret',DEST)))

    def test_throttle_status_and_retry_after(self):
        req=Request(HttpResult(429,retry_after=120))
        with self.assertRaises(GraphError) as exc:
            self.reader(req).get_json(BASE+'/items/doc')
        self.assertEqual((exc.exception.status,exc.exception.retry_after),(429,120))

    def test_adapter_with_authenticated_transport(self):
        def obj(value):
            return HttpResult(200,json.dumps(value).encode())
        cursor=BASE+'/root/delta?token=opaque'
        meta={'id':'doc','parentReference':{'driveId':'drive1'},'file':{'mimeType':'text/plain'},'eTag':'v1','size':4}
        request=Request(token_response(),obj({'value':[{'id':'doc'}],'@odata.deltaLink':cursor}),
                        obj(meta),HttpResult(302,location=DEST),HttpResult(200,b'Rule'),obj(meta))
        token=EntraApplicationToken(tenant_id=TENANT,client_id=APP,secret_provider=lambda:'synthetic-secret',enabled=True,request=request)
        reader=MicrosoftGraphReader(drive_id='drive1',token_source=token,download_hosts=frozenset({'example.sharepoint.com'}),enabled=True,request=request)
        class Access:
            def subjects(self,**kwargs):
                return ('staff',)
        page=MicrosoftDriveAdapter(drive_id='drive1',reader=reader,access=Access()).fetch_page(None)
        self.assertEqual(page.resources[0].payload,b'Rule')
        self.assertEqual(page.next_cursor,cursor)
        self.assertEqual(len(request.calls),6)
        self.assertEqual(sum(call[0]=='POST' for call in request.calls),1)
        self.assertNotIn('Authorization',request.calls[4][2]['headers'])
