import unittest

from ruleledger.ingestion.connector_contract import AccessRevoked, ConnectorRejected, ConnectorThrottled
from ruleledger.ingestion.microsoft_drive import CursorExpired, GraphError, MicrosoftDriveAdapter


BASE='https://graph.microsoft.com/v1.0/drives/drive1'
NEXT=BASE+'/root/delta?token=opaque'


class Reader:
    def __init__(self):
        self.calls=[]
        self.page={'value':[{'id':'doc'}],'@odata.deltaLink':NEXT}
        self.metadata={'id':'doc','parentReference':{'driveId':'drive1'},'file':{'mimeType':'text/plain'},'eTag':'revision1','size':4}

    def get_json(self,url):
        self.calls.append(url)
        result=self.page if '/root/delta?' in url else self.metadata
        if isinstance(result,Exception):
            raise result
        return result

    def download(self,url, *, max_bytes):
        self.calls.append(url)
        return b'Rule'


class Access:
    def subjects(self,**kwargs):
        return ('staff',)


class MicrosoftDriveTests(unittest.TestCase):
    def setUp(self):
        self.reader=Reader()
        self.adapter=MicrosoftDriveAdapter(drive_id='drive1',reader=self.reader,access=Access())

    def test_current_file_and_continuation(self):
        page=self.adapter.fetch_page(None)
        self.assertEqual(page.next_cursor,NEXT)
        item=page.resources[0]
        self.assertEqual((item.status,item.payload,item.subjects),('active',b'Rule',('staff',)))
        self.assertEqual(self.reader.calls,[BASE+'/root/delta?$top=5',BASE+'/items/doc',BASE+'/items/doc/content',BASE+'/items/doc'])
        self.assertEqual(self.adapter.fetch_page(NEXT).resources[0].revision_id,item.revision_id)

    def test_scope_and_cursor_validation_before_requests(self):
        for url in ('https://example.invalid/v1.0/drives/drive1/root/delta?token=x',NEXT.replace('drive1','drive2'),NEXT.replace('https:','http:'),NEXT+'#frag'):
            with self.subTest(url=url),self.assertRaises(ConnectorRejected):
                self.adapter.fetch_page(url)
        self.assertEqual(self.reader.calls,[])
        self.reader.page['@odata.deltaLink']=NEXT.replace('drive1','drive2')
        with self.assertRaises(ConnectorRejected):
            self.adapter.fetch_page(None)
        self.assertEqual(len(self.reader.calls),1)

    def test_no_verified_acl_no_download(self):
        adapter=MicrosoftDriveAdapter(drive_id='drive1',reader=self.reader)
        self.assertEqual(adapter.fetch_page(None).resources[0].status,'access_revoked')
        self.assertNotIn(BASE+'/items/doc/content',self.reader.calls)

    def test_tombstone_and_duplicate_hint(self):
        self.reader.page['value']=[{'id':'doc'},{'id':'doc','deleted':{}}]
        self.reader.metadata=GraphError(404)
        page=self.adapter.fetch_page(None)
        self.assertEqual(len(page.resources),1)
        self.assertEqual(page.resources[0].status,'deleted')

    def test_stale_delete_hint_refetches_current_file(self):
        self.reader.page['value']=[{'id':'doc','deleted':{}}]
        self.assertEqual(self.adapter.fetch_page(None).resources[0].status,'active')

    def test_expired_cursor_and_revoked_drive(self):
        for code,error in ((410,CursorExpired),(403,AccessRevoked),(429,ConnectorRejected)):
            self.reader.page=GraphError(code)
            with self.subTest(code=code),self.assertRaises(error):
                self.adapter.fetch_page(NEXT)

    def test_throttle_preserves_retry_after(self):
        self.reader.page=GraphError(429,120)
        with self.assertRaises(ConnectorThrottled) as exc:
            self.adapter.fetch_page(NEXT)
        self.assertEqual(exc.exception.retry_after,120)

    def test_changed_acl_and_cross_drive_item(self):
        class ChangingAccess:
            def __init__(self):
                self.calls=0
            def subjects(self,**kwargs):
                self.calls+=1
                return ('staff',) if self.calls==1 else ()
        adapter=MicrosoftDriveAdapter(drive_id='drive1',reader=self.reader,access=ChangingAccess())
        self.assertEqual(adapter.fetch_page(None).resources[0].status,'access_revoked')
        self.reader.metadata['parentReference']['driveId']='drive2'
        with self.assertRaises(ConnectorRejected):
            self.adapter.fetch_page(None)
