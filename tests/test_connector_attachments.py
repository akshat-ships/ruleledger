"""M54: attachments of email from a connected mailbox become sources with exactly the email's readers and lifetime."""

from email.message import EmailMessage
import os
import unittest

try:
    from test_publication_db import PublicationTests
except ImportError:  # pragma: no cover
    from tests.test_publication_db import PublicationTests

PDF = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'
CSV = b'vendor,tolerance\nNorthwind,3%\n'


def email(*parts, subject='Revised SOP'):
    message = EmailMessage()
    message['From'], message['To'], message['Subject'] = 'ops@contoso.example', 'ap@contoso.example', subject
    message['Message-ID'] = '<m1@contoso.example>'
    message.set_content('Please use the attached from Monday.')
    for name, kind, content in parts:
        maintype, subtype = kind.split('/')
        message.add_attachment(content, maintype=maintype, subtype=subtype, filename=name)
    return message.as_bytes()


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class ConnectorAttachmentTests(PublicationTests):
    def setUp(self):
        super().setUp()
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.connectors import create_connection
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true) ON CONFLICT DO NOTHING")
        self.scope = dict(organization_id='a', workspace_id='admissions', identity=IdentityReference('https://identity.example', 'owner'))
        self.connection_id = create_connection(self.db, **self.scope, provider='microsoft-mailbox', collection_id='box',
                                               identity_issuer='https://identity.example')

        class Adapter:
            provider, collection_id, page = 'microsoft-mailbox', 'box', None

            def fetch_page(self, cursor):
                return self.page

            def refresh_resource(self, resource_id):
                return self.refreshed
        self.adapter = Adapter()
        self.pages = 0

    def sync(self, *resources):
        from ruleledger.ingestion.connector_contract import ChangePage
        from ruleledger.persistence.connectors import sync_one
        self.pages += 1
        self.adapter.page = ChangePage(f'p{self.pages}', tuple(resources))
        self.assertTrue(sync_one(self.db, organization_id='a', connection_id=self.connection_id, adapter=self.adapter))

    @staticmethod
    def mail(payload, revision='r1', subjects=('owner', 'staff'), status='active'):
        from ruleledger.ingestion.connector_contract import ResourceSnapshot
        if status != 'active':
            return ResourceSnapshot('msg1', status)
        return ResourceSnapshot('msg1', 'active', revision, 'message/rfc822', payload, subjects)

    def attachments(self):
        return self.db.execute('''SELECT x.position,x.name,x.status,p.media_type,
            (SELECT array_agg(g.principal_id ORDER BY g.principal_id) FROM revision_access_grants g
              WHERE g.source_id=x.source_id AND g.revoked_at IS NULL AND g.expires_at>now())
            FROM connector_attachments x JOIN revision_payloads p ON (p.organization_id,p.source_id,p.revision_id)=(x.organization_id,x.source_id,x.revision_id)
            ORDER BY x.position''').fetchall()

    def test_each_readable_attachment_is_a_source_with_the_emails_readers(self):
        self.sync(self.mail(email(('AP SOP v3.pdf', 'application/pdf', PDF), ('rates.csv', 'text/csv', CSV),
                                  ('run.exe', 'application/octet-stream', b'MZ\x90\x00'), ('fake.pdf', 'application/pdf', b'not a pdf'))))
        self.assertEqual(self.attachments(), [(1, 'AP SOP v3.pdf', 'active', 'application/pdf', ['employee', 'owner']),
                                              (2, 'rates.csv', 'active', 'text/csv', ['employee', 'owner'])])
        # Queued for parsing like any source, and named by their file name in the source list.
        sources = [r[0] for r in self.db.execute('SELECT source_id FROM connector_attachments ORDER BY position')]
        self.assertEqual(self.db.execute('SELECT count(*) FROM ingestion_jobs WHERE source_id=ANY(%s)', (sources,)).fetchone()[0], 2)
        from ruleledger.persistence.source_inventory import source_names
        with self.db.cursor() as cur:
            self.assertEqual(sorted(source_names(cur, 'a', 'admissions', sources).values()), ['AP SOP v3.pdf', 'rates.csv'])

    def test_attachments_follow_the_email_readers_edits_and_deletion(self):
        both = email(('AP SOP v3.pdf', 'application/pdf', PDF), ('rates.csv', 'text/csv', CSV))
        self.sync(self.mail(both))
        # Someone loses access to the email: and to its attachments.
        self.sync(self.mail(both, subjects=('owner',)))
        self.assertEqual([r[4] for r in self.attachments()], [['owner'], ['owner']])
        # The email is edited to drop the spreadsheet.
        self.sync(self.mail(email(('AP SOP v3.pdf', 'application/pdf', PDF)), revision='r2'))
        self.assertEqual([(r[0], r[2], r[4]) for r in self.attachments()], [(1, 'active', ['employee', 'owner']), (2, 'deleted', None)])
        # The email is deleted (or moved out of the folder).
        self.sync(self.mail(None, status='deleted'))
        self.assertEqual([(r[2], r[4]) for r in self.attachments()], [('deleted', None), ('deleted', None)])

    def test_lost_access_on_refresh_and_disconnecting_take_the_attachments_too(self):
        from ruleledger.persistence.connectors import disconnect, refresh_one
        from ruleledger.ingestion.connector_contract import ResourceSnapshot
        one = email(('AP SOP v3.pdf', 'application/pdf', PDF))
        self.sync(self.mail(one))
        self.db.execute("UPDATE connector_resources SET observed_at=now()-interval '10 minutes'")
        self.adapter.refreshed = ResourceSnapshot('msg1', 'access_revoked')
        self.assertTrue(refresh_one(self.db, organization_id='a', connection_id=self.connection_id, adapter=self.adapter))
        self.assertEqual([(r[2], r[4]) for r in self.attachments()], [('access_revoked', None)])
        self.sync(self.mail(one))
        self.assertEqual([(r[2], r[4]) for r in self.attachments()], [('active', ['employee', 'owner'])])
        disconnect(self.db, **self.scope, connection_id=self.connection_id)
        self.assertEqual([r[4] for r in self.attachments()], [None])

    def test_other_connected_items_and_email_without_attachments_add_nothing(self):
        from ruleledger.ingestion.connector_contract import ResourceSnapshot
        self.sync(self.mail(email()), ResourceSnapshot('doc', 'active', 'v1', 'application/pdf', PDF, ('owner',)))
        self.assertEqual(self.attachments(), [])

    def test_attachment_names_are_cleaned(self):
        from ruleledger.persistence.inbound_email import named_attachments
        [(name, media, _)] = named_attachments(email(('..\\..\\Users\\x\\SOP\x07 v3.pdf', 'application/pdf', PDF)))
        self.assertEqual((name, media), ('SOP v3.pdf', 'application/pdf'))


# The base class's own tests run in test_publication_db.
for _name in [n for n in dir(PublicationTests) if n.startswith('test_') and n not in ConnectorAttachmentTests.__dict__]:
    setattr(ConnectorAttachmentTests, _name, None)
del PublicationTests


if __name__ == '__main__':
    unittest.main()
