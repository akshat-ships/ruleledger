"""Google Workspace connectors (M25): shared drive and Gmail label, audience from one Google group (fake Google, no network)."""

import base64
import json
import os
from pathlib import Path
import unittest
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from ruleledger.ingestion.connector_contract import AccessRevoked, ConnectorRejected, ConnectorThrottled
from ruleledger.ingestion.google_workspace import (EXPORTS, GOOGLE_ISSUER, GoogleGroupMembers, ServiceAccountToken, SCOPE_MEMBERS,
                                                   gmail_collection, google_adapter, parse_collection)
from ruleledger.ingestion.microsoft_transport import HttpResult

DOMAIN = 'contoso.example'
GROUP = f'ap-team@{DOMAIN}'
ADMIN = f'it-admin@{DOMAIN}'
DRIVE_ID = '0AbCdEfGhIjKlMnOp'
F1, F2, F3 = 'file1AbCdEfGh', 'file2AbCdEfGh', 'file3AbCdEfGh'
MSG = '18c0000000000001'
PRIYA, RAVI, MEENA = '100000000000000000001', '100000000000000000002', '100000000000000000003'
MIME = b'From: rohan@northwind.example\r\nSubject: New tolerance\r\nAuthentication-Results: mx.google.com; dmarc=pass\r\n\r\nFrom 1 Jan the price tolerance is 3%.\r\n'


def key_info():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    return {'type': 'service_account', 'client_email': f'ruleledger@project.iam.gserviceaccount.com', 'private_key': pem, 'private_key_id': 'k1'}


try:  # the offline suite runs without optional dependencies
    import cryptography  # noqa: F401
    import jwt  # noqa: F401
    KEY = key_info()
except ImportError:
    KEY = None
NEEDS = unittest.skipIf(KEY is None, 'cryptography and PyJWT not installed')


class Google:
    """Fake Google: token endpoint plus handlers by path; records (scope, subject, url)."""

    def __init__(self, **overrides):
        self.calls, self.overrides = [], overrides
        self.members = [{'type': 'USER', 'id': PRIYA, 'status': 'ACTIVE'}, {'type': 'USER', 'id': RAVI, 'status': 'ACTIVE'},
                        {'type': 'GROUP', 'id': '0abc'}, {'type': 'USER', 'id': MEENA, 'status': 'SUSPENDED'}]
        self.group_perm = {'type': 'group', 'emailAddress': GROUP.upper(), 'role': 'reader'}

    def __call__(self, method, url, *, headers, body=None, max_bytes):
        import jwt
        if url == 'https://oauth2.googleapis.com/token':
            claims = jwt.decode(parse_qs(body.decode())['assertion'][0], options={'verify_signature': False})
            token = json.dumps({'scope': claims['scope'], 'sub': claims.get('sub')})
            return HttpResult(200, json.dumps({'access_token': base64.b64encode(token.encode()).decode(), 'expires_in': 3600}).encode())
        grant = json.loads(base64.b64decode(headers['Authorization'].removeprefix('Bearer ')))
        p = urlsplit(url)
        q = {k: v[0] for k, v in parse_qs(p.query).items()}
        self.calls.append((grant['scope'].rsplit('/', 1)[-1], grant['sub'], p.path, q))
        if p.path in self.overrides:
            value = self.overrides[p.path]
            return HttpResult(value) if isinstance(value, int) else HttpResult(200, value if isinstance(value, bytes) else json.dumps(value).encode())
        value = self.route(p.hostname, p.path, q, grant)
        if isinstance(value, int):
            return HttpResult(value, retry_after=5 if value == 429 else None)
        return HttpResult(200, value if isinstance(value, bytes) else json.dumps(value).encode())

    def route(self, host, path, q, grant):
        if host == 'admin.googleapis.com':
            assert grant == {'scope': SCOPE_MEMBERS, 'sub': ADMIN}
            if path == f'/admin/directory/v1/groups/{GROUP}':
                return {'email': GROUP, 'name': 'AP Team'}
            if path == f'/admin/directory/v1/groups/{GROUP}/members':
                assert q['includeDerivedMembership'] == 'true'
                if 'pageToken' not in q:
                    return {'members': self.members[:2], 'nextPageToken': 'p2'}
                return {'members': self.members[2:]}
        if host == 'www.googleapis.com':
            assert grant['scope'].endswith('drive.readonly') and grant['sub'] is None
            files = {F1: ('application/pdf', '7', b'%PDF-1.4 synthetic'), F2: ('application/vnd.google-apps.document', '3', None),
                     F3: ('application/vnd.google-apps.folder', '1', None)}
            if path == f'/drive/v3/drives/{DRIVE_ID}':
                return {'id': DRIVE_ID, 'name': 'AP Policies'}
            if path == '/drive/v3/changes/startPageToken':
                return {'startPageToken': '100'}
            if path == '/drive/v3/files' and q.get('driveId') == DRIVE_ID:
                return {'files': [{'id': F1}], 'nextPageToken': 'n2'} if 'pageToken' not in q else {'files': [{'id': F2}, {'id': F3}]}
            if path == '/drive/v3/changes':
                return {'changes': [{'fileId': F1}], 'newStartPageToken': '101'}
            for fid, (mime, version, content) in files.items():
                if path == f'/drive/v3/files/{fid}':
                    if q.get('alt') == 'media':
                        return content
                    return {'id': fid, 'mimeType': mime, 'version': version, 'size': str(len(content or b'')), 'driveId': DRIVE_ID}
                if path == f'/drive/v3/files/{fid}/export':
                    assert q['mimeType'] == EXPORTS[mime]
                    return b'PK\x03\x04 synthetic docx'
                if path == f'/drive/v3/files/{fid}/permissions':
                    return {'permissions': [self.group_perm, {'type': 'user', 'emailAddress': 'x@other.example', 'role': 'reader'}]}
            if path == f'/drive/v3/files/{DRIVE_ID}/permissions':
                return {'permissions': [self.group_perm]}
        if host == 'gmail.googleapis.com':
            assert grant['scope'].endswith('gmail.readonly') and grant['sub'] == f'ap-changes@{DOMAIN}'
            base = '/gmail/v1/users/me'
            if path == f'{base}/profile':
                return {'historyId': '5000'}
            if path == f'{base}/labels/Label_7':
                return {'id': 'Label_7', 'name': 'Rule changes'}
            if path == f'{base}/messages':
                assert q['labelIds'] == 'Label_7'
                return {'messages': [{'id': MSG}]}
            if path == f'{base}/messages/{MSG}':
                return {'id': MSG, 'labelIds': ['INBOX', 'Label_7'], 'raw': base64.urlsafe_b64encode(MIME).decode().rstrip('=')}
            if path == f'{base}/history':
                return {'history': [{'messagesAdded': [{'message': {'id': MSG}}]}], 'historyId': '5003'}
        return 404


def drive(google):
    return google_adapter('google-drive', DRIVE_ID, key_info=KEY, admin_subject=ADMIN, group=GROUP, request=google)


def gmail(google):
    return google_adapter('gmail-label', gmail_collection(f'ap-changes@{DOMAIN}', 'Label_7'), key_info=KEY, admin_subject=ADMIN, group=GROUP,
                          request=google)


@NEEDS
class GoogleUnitTests(unittest.TestCase):
    def test_collection_identifiers(self):
        self.assertEqual(gmail_collection(f'AP-Changes@{DOMAIN.upper()}', 'Label_7'), f'ap-changes!{DOMAIN}!!Label_7')
        self.assertEqual(parse_collection('gmail-label', f'ap-changes!{DOMAIN}!!Label_7'), {'mailbox': f'ap-changes@{DOMAIN}', 'label': 'Label_7'})
        for bad in (('gmail-label', f'ap+x!{DOMAIN}!!Label_7'), ('gmail-label', f'ap!{DOMAIN}!!Label_x'), ('google-drive', 'short'),
                    ('gmail-label', f'a!b!{DOMAIN}!!INBOX')):
            with self.assertRaises(ConnectorRejected):
                parse_collection(*bad)

    def test_members_are_active_users_across_pages(self):
        members = GoogleGroupMembers(group=GROUP, token_source=ServiceAccountToken(key_info=KEY, scope=SCOPE_MEMBERS, subject=ADMIN, enabled=True,
                                                                                   request=Google()), request=Google())
        self.assertEqual(members.members(), (PRIYA, RAVI))  # nested group entry and suspended user skipped
        with self.assertRaises(ConnectorRejected):  # membership needs a delegated directory token
            GoogleGroupMembers(group=GROUP, token_source=ServiceAccountToken(key_info=KEY, scope=SCOPE_MEMBERS, enabled=True))

    def test_drive_lists_then_follows_changes_with_least_scopes(self):
        google = Google()
        adapter = drive(google)
        self.assertEqual(adapter.identity_issuer, GOOGLE_ISSUER)
        first = adapter.fetch_page(None)
        self.assertEqual(first.next_cursor, 'list:100:n2')
        (pdf,) = first.resources
        self.assertEqual((pdf.status, pdf.revision_id, pdf.media_type, pdf.subjects), ('active', 'v7', 'application/pdf', (PRIYA, RAVI)))
        second = adapter.fetch_page(first.next_cursor)
        self.assertEqual(second.next_cursor, 'changes:100')
        doc, folder = second.resources
        self.assertEqual((doc.media_type, folder.status), (EXPORTS['application/vnd.google-apps.document'], 'deleted'))
        third = adapter.fetch_page(second.next_cursor)
        self.assertEqual((third.next_cursor, [r.resource_id for r in third.resources]), ('changes:101', [F1]))
        self.assertTrue(all(sub is None for scope, sub, *_ in google.calls if scope == 'drive.readonly'))

    def test_drive_files_without_the_group_are_withheld(self):
        google = Google()
        google.group_perm = {'type': 'group', 'emailAddress': f'everyone@{DOMAIN}', 'role': 'reader'}
        self.assertEqual(drive(google).refresh_resource(F1).status, 'access_revoked')
        paged = Google(**{f'/drive/v3/files/{F1}/permissions': {'permissions': [{'type': 'group', 'emailAddress': GROUP, 'role': 'reader'}],
                                                                 'nextPageToken': 'x'}})
        self.assertEqual(drive(paged).refresh_resource(F1).status, 'access_revoked')
        self.assertEqual(drive(Google(**{f'/drive/v3/files/{F1}': 404})).refresh_resource(F1).status, 'deleted')
        lost = Google(**{f'/admin/directory/v1/groups/{GROUP}/members': 403})
        self.assertEqual(drive(lost).refresh_resource(F1).status, 'access_revoked')

    def test_gmail_label_then_history(self):
        google = Google()
        adapter = gmail(google)
        page = adapter.fetch_page(None)
        (message,) = page.resources
        self.assertEqual((page.next_cursor, message.media_type, message.subjects), ('history:5000', 'message/rfc822', (PRIYA, RAVI)))
        self.assertIn(b'dmarc=pass', message.payload)
        self.assertEqual(adapter.fetch_page(page.next_cursor).next_cursor, 'history:5003')
        moved = Google(**{f'/gmail/v1/users/me/messages/{MSG}': {'id': MSG, 'labelIds': ['INBOX'], 'raw': 'eA'}})
        self.assertEqual(gmail(moved).refresh_resource(MSG).status, 'deleted')  # label removed
        expired = Google(**{'/gmail/v1/users/me/history': 404})
        self.assertEqual(gmail(expired).fetch_page('history:4000').next_cursor, 'list:5000:')

    def test_escapes_throttling_and_refusals(self):
        with self.assertRaises(ConnectorThrottled):
            drive(Google(**{'/drive/v3/changes/startPageToken': 429})).fetch_page(None)
        adapter = drive(Google())
        with self.assertRaises(ConnectorRejected):
            adapter._reader.get('https://www.googleapis.com/drive/v3/../../oauth2/v1/userinfo')
        with self.assertRaises(ConnectorRejected):
            adapter._reader.get('https://evil.example/drive/v3/files')

        def refuse(method, url, **kw):
            return HttpResult(401)
        with self.assertRaises(AccessRevoked):
            ServiceAccountToken(key_info=KEY, scope=SCOPE_MEMBERS, subject=ADMIN, enabled=True, request=refuse).token()

    def test_drive_links(self):
        from ruleledger.persistence.connections import TargetInvalid, collection_for
        self.assertEqual(collection_for('google-drive', link=f'https://drive.google.com/drive/u/0/folders/{DRIVE_ID}'), DRIVE_ID)
        with self.assertRaises(TargetInvalid):
            collection_for('google-drive', link=f'https://evil.example/drive/folders/{DRIVE_ID}')


@NEEDS
@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class GoogleActivationTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.persistence.authorization import IdentityReference
        self.db = psycopg.connect(os.environ['RULELEDGER_TEST_DATABASE_URL'], autocommit=True)
        self.schema = 'ruleledger_test_' + uuid4().hex
        self.addCleanup(self.db.close)
        self.db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.db.execute, sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        self.db.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(self.schema)))
        for migration in sorted((Path(__file__).resolve().parents[1] / 'backend/migrations').glob('*.sql')):
            self.db.execute(migration.read_text())
        self.db.execute("SELECT set_config('ruleledger.organization_id','a',false)")
        self.db.execute("INSERT INTO organizations VALUES ('a','A')")
        self.db.execute("INSERT INTO workspaces VALUES ('a','ap','AP')")
        for principal, role in (('owner', 'owner'), ('admin', 'owner'), ('priya', 'employee'), ('ravi', 'employee')):
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://id.example',%s,%s,true)", (principal, principal))
        from ruleledger.admin import grant_admin, link_google
        grant_admin(self.db, organization_id='a', principal_id='admin', actor='operator')
        link_google(self.db, organization_id='a', workspace_id='ap', actor='admin', principal_id='priya', account=PRIYA)
        self.owner = dict(organization_id='a', workspace_id='ap', identity=IdentityReference('https://id.example', 'owner'))

    def requested(self, provider, collection=None, link=None):
        from ruleledger.persistence.connections import request_connection
        request = request_connection(self.db, **self.owner, provider=provider, label='AP', collection_id=collection, link=link, authorized=True)['request_id']
        self.db.execute("INSERT INTO connector_admin_reviews (organization_id,workspace_id,request_id,reviewed_by,approved) VALUES ('a','ap',%s,'admin',true)",
                        (request,))
        return request

    def activate(self, request, google, **kw):
        from ruleledger.persistence.google_activation import activate_google_connection
        args = dict(organization_id='a', workspace_id='ap', request_id=request, domain=DOMAIN, group=GROUP, key_info=KEY, admin_subject=ADMIN,
                    actor='admin', statement='AP Team is the member group of the AP Policies shared drive', request=google)
        return activate_google_connection(self.db, **{**args, **kw})

    def test_shared_drive_end_to_end_with_linked_google_accounts(self):
        from contextlib import nullcontext
        from ruleledger.persistence.connector_scheduler import tick
        from ruleledger.persistence.connections import list_connections
        from ruleledger.persistence.google_activation import GoogleAccessFactory
        google = Google()
        request = self.requested('google-drive', link=f'https://drive.google.com/drive/folders/{DRIVE_ID}')
        with self.assertRaisesRegex(ConnectorRejected, 'Workspace domain'):
            self.activate(request, google, group='ap-team@elsewhere.example')
        with self.assertRaisesRegex(ConnectorRejected, 'organization administrator'):
            self.activate(request, google, actor='owner')
        missing = Google()
        missing.group_perm = {'type': 'group', 'emailAddress': f'other@{DOMAIN}', 'role': 'reader'}
        with self.assertRaisesRegex(ConnectorRejected, 'not a member of this shared drive'):
            self.activate(request, missing)
        self.assertEqual(self.db.execute('SELECT count(*) FROM connector_connections').fetchone()[0], 0)
        result = self.activate(request, google)
        self.assertEqual((result['group_name'], result['members']), ('AP Team', 2))
        self.assertEqual(self.activate(request, google)['connection_id'], result['connection_id'])
        (listed,) = list_connections(self.db, **self.owner)
        self.assertEqual((listed['kind'], listed['readers']), ('Google shared drive', 'Members of AP Team'))
        factory = GoogleAccessFactory(organization_id='a', connection_factory=lambda: nullcontext(self.db), key_info_provider=lambda: KEY,
                                      admin_subject=ADMIN, domain=DOMAIN, enabled=True, request=google)
        self.db.execute("UPDATE connector_schedules SET next_refresh_at=now()+interval '1 hour'")
        self.assertTrue(tick(self.db, 'a', adapter_factory=factory))
        grants = {r[0] for r in self.db.execute('SELECT principal_id FROM revision_access_grants WHERE revoked_at IS NULL')}
        self.assertEqual(grants, {'priya'})  # Ravi is in the group but his Google account is not linked to him
        with self.assertRaises(ConnectorRejected):
            GoogleAccessFactory(organization_id='a', connection_factory=lambda: nullcontext(self.db), key_info_provider=lambda: KEY,
                                admin_subject=ADMIN, domain='elsewhere.example', enabled=True, request=google)('a', result['connection_id'])

    def test_gmail_label_activation(self):
        request = self.requested('gmail-label', collection=gmail_collection(f'ap-changes@{DOMAIN}', 'Label_7'))
        self.assertEqual(self.activate(request, Google())['members'], 2)
        other = self.requested('gmail-label', collection=gmail_collection('ap@elsewhere.example', 'INBOX'))
        with self.assertRaisesRegex(ConnectorRejected, 'mailbox must be in your Workspace domain'):
            self.activate(other, Google())

    def test_google_activations_need_a_domain_and_group(self):
        import psycopg
        request = self.requested('google-drive', collection=DRIVE_ID)
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.db.execute("""INSERT INTO connector_activations (organization_id,workspace_id,request_id,connection_id,provider,collection_id,
                google_domain,readers_group_email,readers_group_name,verified_at) VALUES ('a','ap',%s,'c','google-drive',%s,%s,%s,'AP',now())""",
                            (request, DRIVE_ID, DOMAIN, 'ap-team@elsewhere.example'))

    def test_google_account_links_in_administration(self):
        from ruleledger.persistence import administration as admin
        from ruleledger.persistence.authorization import IdentityReference
        me = IdentityReference('https://id.example', 'admin')
        admin.link_account(self.db, organization_id='a', identity=me, kind='google', workspace_id='ap', principal_id='ravi', user=RAVI)
        ravi = next(p for p in admin.people(self.db, organization_id='a', identity=me) if p['principal_id'] == 'ravi')
        self.assertIn({'kind': 'google', 'scope': None, 'subject': RAVI, 'active': True}, ravi['accounts'])
        with self.assertRaisesRegex(admin.AdminRequestRejected, 'linked to someone else'):
            admin.link_account(self.db, organization_id='a', identity=me, kind='google', workspace_id='ap', principal_id='ravi', user=PRIYA)
        with self.assertRaisesRegex(admin.AdminRequestRejected, '5 to 30 digits'):
            admin.link_account(self.db, organization_id='a', identity=me, kind='google', workspace_id='ap', principal_id='ravi', user='ravi@x')


if __name__ == '__main__':
    unittest.main()
