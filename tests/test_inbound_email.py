"""Forwarding addresses (M22): allowed senders, the receiving service's DMARC verdict only, dedupe, audience."""

import hashlib
import hmac
import os
from pathlib import Path
import time
import unittest
from uuid import uuid4

from ruleledger.api.inbound_email import signed
from ruleledger.persistence.authorization import IdentityReference

ISSUER = 'https://id.example'
SECRET = 's' * 40


def mail(sender='Rohan <rohan@northwind.com>', results='mx.inbound.test; spf=pass smtp.mailfrom=northwind.com; dkim=pass; dmarc=pass',
         message_id='<abc@northwind.com>', body='From 1 May, Northwind invoices over 5 lakh need the CFO.', extra=''):
    head = f'Authentication-Results: {results}\r\n' if results else ''
    return (f'{head}{extra}From: {sender}\r\nTo: ap@northwind.com\r\nSubject: Revised approval limit\r\nMessage-ID: {message_id}\r\n'
            f'Date: Mon, 20 Apr 2026 09:00:00 +0530\r\nContent-Type: text/plain\r\n\r\n{body}\r\n').encode()


def with_attachments(*files, message_id='<att@northwind.com>'):
    from email.message import EmailMessage
    m = EmailMessage()
    m['Authentication-Results'] = 'mx.inbound.test; dmarc=pass'
    m['From'], m['To'], m['Subject'], m['Message-ID'] = 'Rohan <rohan@northwind.com>', 'ap@northwind.com', 'Revised SOP', message_id
    m.set_content('Revised SOP attached.')
    for name, maintype, subtype, data in files:
        m.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return m.as_bytes()


class SignatureTests(unittest.TestCase):
    def test_signature_binds_time_recipient_and_body(self):
        ts = str(int(time.time()))
        good = 'v1=' + hmac.new(SECRET.encode(), f'{ts}.ap-x@in.example.com.'.encode() + b'body', hashlib.sha256).hexdigest()
        self.assertTrue(signed(SECRET, ts, 'ap-x@in.example.com', good, b'body'))
        self.assertFalse(signed(SECRET, ts, 'other@in.example.com', good, b'body'))  # moved to another address
        self.assertFalse(signed(SECRET, ts, 'ap-x@in.example.com', good, b'body2'))
        self.assertFalse(signed(SECRET, str(int(ts) - 600), 'ap-x@in.example.com', good, b'body'))  # replay
        self.assertFalse(signed('short', ts, 'ap-x@in.example.com', good, b'body'))


class EndpointTests(unittest.TestCase):
    def setUp(self):
        try:
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest('API dependencies not installed')
        from contextlib import nullcontext
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        from ruleledger.api.config import Settings
        from ruleledger.api.inbound_email import InboundEmailBinding
        from ruleledger.api.main import create_app
        public = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key().public_bytes(
            Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
        settings = Settings('a', 'https://identity.example', 'ruleledger-api', public, 'not-used', inbound_email_domain='in.example.com')
        binding = InboundEmailBinding(signing_secret=lambda: SECRET, authserv_id='mx.inbound.test', connection_factory=lambda: nullcontext(object()))
        self.client = TestClient(create_app(settings, inbound_email_binding=binding))

    def post(self, body, recipient='northwind-changes-0123456789@in.example.com', secret=SECRET, ts=None):
        ts = ts or str(int(time.time()))
        sig = 'v1=' + hmac.new(secret.encode(), f'{ts}.{recipient}.'.encode() + body, hashlib.sha256).hexdigest()
        return self.client.post('/inbound-email', content=body, headers={'X-Ruleledger-Timestamp': ts, 'X-Ruleledger-Recipient': recipient,
                                                                         'X-Ruleledger-Signature': sig, 'Content-Type': 'message/rfc822'})

    def test_signed_requests_reach_receive_and_others_do_not(self):
        from unittest.mock import patch
        from ruleledger.persistence.inbound_email import InboundRejected
        with patch('ruleledger.api.inbound_email.receive', return_value={'outcome': 'accepted', 'source_id': 'x'}) as receive:
            result = self.post(mail())
            self.assertEqual((result.status_code, result.json()), (202, {'outcome': 'accepted'}))  # source id not echoed
            self.assertEqual(receive.call_args.kwargs['local_part'], 'northwind-changes-0123456789')
            self.assertEqual(self.post(mail(), secret='x' * 40).status_code, 401)
            self.assertEqual(self.post(mail(), recipient='someone@other.example.com').status_code, 404)  # not our domain
            self.assertEqual(receive.call_count, 1)
        with patch('ruleledger.api.inbound_email.receive', side_effect=InboundRejected('Unknown address')):
            self.assertEqual(self.post(mail()).status_code, 404)
        with patch('ruleledger.api.inbound_email.receive', side_effect=RuntimeError('db down')):
            self.assertEqual(self.post(mail()).status_code, 503)  # the mail service retries


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class InboundDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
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
        for principal, role in (('owner', 'owner'), ('ravi', 'employee')):
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a',%s,%s,%s,true)", (ISSUER, principal, principal))
        from ruleledger.persistence.inbound_email import create_address
        self.address = create_address(self.db, **self.who('owner'), label='Northwind changes', allowed_domains=['Northwind.com', '@kestrel.in'],
                                      audience='workspace')

    def who(self, principal):
        return dict(organization_id='a', workspace_id='ap', identity=IdentityReference(ISSUER, principal))

    def receive(self, payload):
        from ruleledger.persistence.inbound_email import receive
        return receive(self.db, local_part=self.address['local_part'], payload=payload, authserv_id='mx.inbound.test')

    def test_authenticated_mail_from_an_allowed_domain_is_captured_once_with_the_address_audience(self):
        first = self.receive(mail())
        self.assertEqual(first['outcome'], 'accepted')
        self.assertEqual(self.receive(mail())['outcome'], 'duplicate')  # CC and forward of the same message
        self.assertEqual(self.receive(mail(sender='Anil <anil@ap.kestrel.in>', message_id='<k1@kestrel.in>',
                                           results='mx.inbound.test; dmarc=pass'))['outcome'], 'accepted')  # subdomain
        self.assertEqual(self.receive(mail(body='Correction: 4 lakh.'))['outcome'], 'accepted')  # same Message-ID, new text: new revision
        rows = self.db.execute("SELECT count(DISTINCT source_id),count(*) FROM source_revisions WHERE source_id LIKE 'manual:email-%'").fetchone()
        self.assertEqual(rows, (2, 3))
        self.assertEqual(self.db.execute("SELECT media_type FROM revision_payloads LIMIT 1").fetchone(), ('message/rfc822',))
        self.assertEqual(self.db.execute('SELECT count(*) FROM ingestion_jobs').fetchone()[0], 3)  # parsed and triaged like any email
        self.assertEqual(self.db.execute("SELECT audience,set_by FROM source_audiences WHERE source_id=%s", (first['source_id'],)).fetchone(),
                         ('workspace', 'owner'))
        from ruleledger.persistence.source_audience import refresh
        refresh(self.db, 'a')
        self.assertIsNotNone(self.db.execute("SELECT 1 FROM revision_access_grants WHERE principal_id='ravi' AND source_id=%s",
                                             (first['source_id'],)).fetchone())

    def test_readable_attachments_become_their_own_sources_with_the_same_readers(self):
        pdf = b'%PDF-1.4 synthetic SOP v4'
        payload = with_attachments(('AP SOP v4.pdf', 'application', 'pdf', pdf),
                                   ('rates.csv', 'application', 'octet-stream', b'vendor,rate\nNorthwind,3%\n'),  # by extension
                                   ('fake.pdf', 'application', 'pdf', b'MZ not a pdf'),  # content does not match: skipped
                                   ('setup.exe', 'application', 'octet-stream', b'MZ'))
        result = self.receive(payload)
        self.assertEqual((result['outcome'], result['attachments']), ('accepted', 2))
        rows = self.db.execute('''SELECT r.source_id,p.media_type FROM source_revisions r JOIN revision_payloads p
            ON (p.organization_id,p.source_id,p.revision_id)=(r.organization_id,r.source_id,r.id) ORDER BY r.source_id''').fetchall()
        self.assertEqual(rows, [(result['source_id'], 'message/rfc822'), (result['source_id'] + '-a1', 'application/pdf'),
                                (result['source_id'] + '-a2', 'text/csv')])
        audiences = {r[0] for r in self.db.execute("SELECT audience FROM source_audiences WHERE source_id LIKE %s", (result['source_id'] + '%',))}
        self.assertEqual(audiences, {'workspace'})
        self.assertEqual(self.receive(payload)['attachments'], 0)  # duplicate message: nothing again

    def test_refusals_store_nothing_but_the_outcome(self):
        cases = {
            'sender_not_allowed': mail(sender='x@evil.com', results='mx.inbound.test; dmarc=pass'),
            'unauthenticated': mail(results='mx.inbound.test; spf=softfail; dmarc=fail'),
            'malformed': mail(sender='not an address'),
        }
        for outcome, payload in cases.items():
            self.assertEqual(self.receive(payload)['outcome'], outcome)
        # A forged verdict written by the sender, below the receiving service's own header, is ignored.
        forged = mail(results='mx.inbound.test; dmarc=fail', extra='Authentication-Results: mx.inbound.test; dmarc=pass\r\n')
        self.assertEqual(self.receive(forged)['outcome'], 'unauthenticated')
        other_service = mail(results='attacker.example; dmarc=pass')
        self.assertEqual(self.receive(other_service)['outcome'], 'unauthenticated')
        self.assertEqual(self.db.execute('SELECT count(*) FROM source_revisions').fetchone()[0], 0)
        logged = self.db.execute('SELECT outcome,sender_domain,source_id FROM inbound_email_log ORDER BY received_at').fetchall()
        self.assertEqual([r[0] for r in logged], ['sender_not_allowed', 'unauthenticated', 'malformed', 'unauthenticated', 'unauthenticated'])
        self.assertEqual(logged[0][1:], ('evil.com', None))

    def test_owners_manage_addresses(self):
        from ruleledger.persistence.inbound_email import InboundRejected, create_address, disable_address, list_addresses, receive
        from ruleledger.persistence.publication import PublicationRejected
        with self.assertRaises(PublicationRejected):
            create_address(self.db, **self.who('ravi'), label='x', allowed_domains=['a.com'], audience='owners')
        for bad in ([], ['not a domain'], ['a.com'] * 0):
            with self.assertRaises(InboundRejected):
                create_address(self.db, **self.who('owner'), label='x', allowed_domains=bad, audience='owners')
        self.receive(mail())
        self.receive(mail(sender='x@evil.com'))
        (item,) = list_addresses(self.db, **self.who('owner'))
        self.assertEqual((item['allowed_domains'], item['accepted_30d'], item['refused_30d']), (['kestrel.in', 'northwind.com'], 1, 1))
        self.assertRegex(item['local_part'], r'^northwind-changes-[0-9a-f]{10}$')
        disable_address(self.db, **self.who('owner'), address_id=self.address['address_id'])
        self.assertEqual(self.receive(mail(message_id='<new@northwind.com>'))['outcome'], 'address_disabled')
        with self.assertRaisesRegex(InboundRejected, 'Unknown address'):
            receive(self.db, local_part='guess-0000000000', payload=mail(), authserv_id='mx.inbound.test')

    def test_the_inbound_role_needs_only_its_contract(self):
        from psycopg import sql
        from ruleledger.api.inbound_email import EXECUTE, INSERT, TABLES, UPDATE, check_inbound_role
        role = sql.Identifier('ruleledger_inbound_' + uuid4().hex)
        self.db.execute(sql.SQL('CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS').format(role))
        try:
            self.db.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(self.schema), role))
            self.db.execute(sql.SQL('GRANT SELECT ON {} TO {}').format(sql.SQL(',').join(sql.Identifier(t) for t in TABLES), role))
            for action, grants in (('INSERT', INSERT), ('UPDATE', UPDATE)):
                for table, cols in grants.items():
                    self.db.execute(sql.SQL('GRANT {} ({}) ON {} TO {}').format(sql.SQL(action), sql.SQL(',').join(sql.Identifier(c) for c in cols),
                                                                               sql.Identifier(table), role))
            for fn in EXECUTE:
                self.db.execute(sql.SQL('GRANT EXECUTE ON FUNCTION {} TO {}').format(sql.SQL(fn), role))
            self.db.execute("RESET ruleledger.organization_id")
            self.db.execute(sql.SQL('SET ROLE {}').format(role))
            check_inbound_role(self.db)
            self.assertEqual(self.receive(mail())['outcome'], 'accepted')
            self.assertEqual(self.receive(with_attachments(('a.pdf', 'application', 'pdf', b'%PDF-1.4 x')))['attachments'], 1)
            with self.assertRaises(Exception):
                with self.db.transaction():
                    self.db.execute('SELECT count(*) FROM canonical_blocks')  # nothing beyond the contract
        finally:
            self.db.execute('RESET ROLE')
            self.db.execute(sql.SQL('DROP OWNED BY {}').format(role))
            self.db.execute(sql.SQL('DROP ROLE {}').format(role))


if __name__ == '__main__':
    unittest.main()
