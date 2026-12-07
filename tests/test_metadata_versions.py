"""Document metadata with provenance, version matching, and owner-reviewed supersession.

Synthetic AP fixtures. The database tests are opt-in (RULELEDGER_TEST_DATABASE_URL).
"""

import importlib.util
import io
import os
from datetime import date
from pathlib import Path
import unittest
from uuid import uuid4

from ruleledger.domain.versions import DocumentIdentity, match, normalized_title
from ruleledger.ingestion.documents import DOCX, parse_document
from ruleledger.ingestion.metadata import infer, parse_date

SOP_V31 = b"""# AP Standard Operating Procedure

Version: 3.1
Effective: 1 July 2023
Owner: AP Lead
Reference: AP-SOP-04

## Price tolerance

Excess over the PO price is allowed up to 2% of line value.
"""
SOP_V40 = SOP_V31.replace(b'Version: 3.1', b'Version: 4.0').replace(b'1 July 2023', b'1 April 2026').replace(
    b'2% of line value', b'the lower of 1% of line value and Rs 500')


def fields(blocks, media='text/markdown', origin='upload:file.md'):
    return {k: (f.value, f.locator) for k, f in infer(blocks, media_type=media, origin_uri=origin).items()}


class MetadataTests(unittest.TestCase):
    def test_markdown_key_value_lines(self):
        out = fields(parse_document(SOP_V31, 'text/markdown'))
        self.assertEqual(out['version'], ('3.1', 'line:3'))
        self.assertEqual(out['effective'], ('2023-07-01', 'line:4'))
        self.assertEqual(out['owner'], ('AP Lead', 'line:5'))
        self.assertEqual(out['ref'], ('AP-SOP-04', 'line:6'))
        self.assertEqual(out['title'], ('AP Standard Operating Procedure', 'line:1'))  # Markdown hashes removed
        self.assertEqual(out['doc_type'][0], 'sop')

    def test_a_rule_sentence_is_not_a_title(self):
        out = fields(parse_document(b'Annual leave carry-forward is capped at 6 days.\n', 'text/plain'), media='text/plain',
                     origin='upload:leave-policy.txt')
        self.assertEqual(out['title'], ('leave-policy', 'origin'))  # the file name, not the rule
        out = fields(parse_document(b'Leave policy\n\nCarry-forward is capped at 6 days.\n', 'text/plain'), media='text/plain')
        self.assertEqual(out['title'][0], 'Leave policy')

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'docx dependency not installed')
    def test_docx_header_table(self):
        from docx import Document
        doc = Document()
        doc.add_heading('Vendor master changes', level=1)
        table = doc.add_table(rows=0, cols=2)
        for key, value in (('Document ID', 'AP-WI-07'), ('Revision', 'Rev 2'), ('Effective from', '15/03/2026'),
                           ('Process owner', 'Vendor master team'), ('Status', 'Approved')):
            cells = table.add_row().cells
            cells[0].text, cells[1].text = key, value
        doc.add_paragraph('Bank changes need a call-back to a known number.')
        buf = io.BytesIO()
        doc.save(buf)
        out = fields(parse_document(buf.getvalue(), DOCX), DOCX)
        self.assertEqual(out['ref'], ('AP-WI-07', 'table:1:row:1'))
        self.assertEqual(out['version'], ('2', 'table:1:row:2'))
        self.assertEqual(out['effective'], ('2026-03-15', 'table:1:row:3'))  # day-first
        self.assertEqual(out['owner'], ('Vendor master team', 'table:1:row:4'))
        self.assertEqual(out['status_hint'], ('current', 'table:1:row:5'))
        self.assertEqual(out['title'], ('Vendor master changes', 'paragraph:1'))

    def test_email_headers_and_file_name(self):
        mail = (b'From: Priya Nair <priya@example.com>\nDate: Mon, 16 Nov 2026 10:12:00 +0530\n'
                b'Subject: Payment run change\n\nPayment run moves to Friday.\n')
        out = fields(parse_document(mail, 'message/rfc822'), 'message/rfc822')
        self.assertEqual(out['title'], ('Payment run change', 'header:subject'))
        self.assertEqual(out['doc_date'], ('2026-11-16', 'header:date'))
        self.assertEqual(out['doc_type'], ('email', 'origin'))
        plain = fields(parse_document(b'Pay MSME vendors within 45 days.', 'text/plain'), 'text/plain',
                       'sharepoint:/sites/ap/Shared%20Documents/MSME_Policy_v2.1.docx')
        self.assertEqual(plain['version'], ('2.1', 'origin'))

    def test_dates(self):
        self.assertEqual(parse_date('w.e.f. 1st April, 2026'), date(2026, 4, 1))
        self.assertEqual(parse_date('March 15, 2026'), date(2026, 3, 15))
        self.assertEqual(parse_date('05/04/2026'), date(2026, 4, 5))
        self.assertEqual(parse_date('Sept 2025'), date(2025, 9, 1))
        self.assertIsNone(parse_date('31/02/2026'))


class VersionMatchTests(unittest.TestCase):
    def doc(self, source, **kw):
        return DocumentIdentity(source, 'r1', **kw)

    def test_reference_and_version(self):
        old = self.doc('a', title='AP SOP', version='3.1', ref='AP-SOP-04')
        new = self.doc('b', title='AP SOP (revised)', version='4.0', ref='ap-sop-04')
        found = match(old, new)
        self.assertEqual((found.newer.source_id, found.older.source_id, found.basis), ('b', 'a', 'reference'))
        self.assertIn('4.0 is later than 3.1', found.reason)
        self.assertIsNone(match(old, self.doc('c', title='AP SOP', version='5', ref='AP-SOP-09')))  # different code

    def test_title_and_dates(self):
        old = self.doc('a', title='MSME Payment Policy 2025', doc_type='policy', effective='2025-04-01')
        new = self.doc('b', title='MSME payment policy - 2026', doc_type='policy', effective='2026-04-01')
        found = match(new, old)
        self.assertEqual((found.newer.source_id, found.basis, found.effective_from), ('b', 'title', '2026-04-01'))

    def test_no_guessing(self):
        self.assertIsNone(match(self.doc('a', title='AP SOP'), self.doc('b', title='AP SOP')))  # cannot tell newer
        self.assertIsNone(match(self.doc('a', title='Policy', version='1'), self.doc('b', title='Policy', version='2')))
        self.assertIsNone(match(self.doc('a', title='AP SOP', version='1'), self.doc('a', title='AP SOP', version='2')))
        self.assertIsNone(match(self.doc('a', title='Travel policy v1', doc_type='policy', version='1'),
                                self.doc('b', title='Travel policy v2', doc_type='faq', version='2')))
        self.assertEqual(normalized_title('AP SOP v4.0 (2026) DRAFT'), 'ap sop')


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class SupersessionDatabaseTests(unittest.TestCase):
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
        self.db.execute("INSERT INTO organizations VALUES ('a','A')")
        self.db.execute("INSERT INTO workspaces VALUES ('a','ap','Accounts payable')")
        for principal, role in (('owner', 'owner'), ('reviewer', 'reviewer')):
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://id.example',%s,%s,true)", (principal, principal))
        self.owner = IdentityReference('https://id.example', 'owner')
        self.reviewer = IdentityReference('https://id.example', 'reviewer')
        self.scope = dict(organization_id='a', workspace_id='ap')

    def ingest(self, source, payload):
        from ruleledger.ingestion.intake import process_one, register_revision
        register_revision(self.db, organization_id='a', workspace_id='ap', source_id=source, origin_uri=f'upload:{source}.md',
                          revision_id='r1', media_type='text/markdown', payload=payload)
        self.assertTrue(process_one(self.db, 'a'))
        for principal in ('owner', 'reviewer'):
            self.db.execute("INSERT INTO revision_access_grants VALUES ('a',%s,'r1',%s,now()+interval '1 day',NULL)", (source, principal))

    def test_new_version_is_proposed_and_owner_acceptance_supersedes(self):
        from ruleledger.persistence.catalog import set_source_authority
        from ruleledger.persistence.publication import PublicationRejected
        from ruleledger.persistence.versions import (
            VersionUnavailable, decide_version_proposal, list_version_proposals, revision_metadata,
        )
        self.ingest('sop31', SOP_V31)
        set_source_authority(self.db, **self.scope, owner_id='owner', source_id='sop31', revision_id='r1', rank=2,
                             rationale='Approved SOP')
        self.ingest('faq', b'# AP FAQ\n\nAsk the AP lead about tolerances.')
        self.ingest('sop40', SOP_V40)
        proposals = list_version_proposals(self.db, **self.scope, identity=self.reviewer)
        self.assertEqual([(p['newer_source_id'], p['older_source_id'], p['basis'], p['effective_from'])
                          for p in proposals], [('sop40', 'sop31', 'reference', date(2026, 4, 1))])
        meta = revision_metadata(self.db, **self.scope, identity=self.owner, source_id='sop40', revision_id='r1')
        self.assertEqual(meta['version'], {'value': '4.0', 'locator': 'line:3', 'confidence': 0.9})
        self.assertEqual(self.db.execute("SELECT status FROM source_authority WHERE source_id='sop31'").fetchone(), ('current',))
        with self.assertRaises(PublicationRejected):  # reviewers may see, only owners decide
            decide_version_proposal(self.db, **self.scope, identity=self.reviewer, proposal_id=proposals[0]['id'],
                                    accept=True, rationale='x')
        decide_version_proposal(self.db, **self.scope, identity=self.owner, proposal_id=proposals[0]['id'],
                                accept=True, rationale='v4.0 approved by the process owner')
        self.assertEqual(dict(self.db.execute("SELECT source_id,(rank,status)::text FROM source_authority ORDER BY 1").fetchall()),
                         {'sop31': '(2,superseded)', 'sop40': '(2,current)'})
        self.assertEqual(list_version_proposals(self.db, **self.scope, identity=self.owner), [])
        with self.assertRaises(VersionUnavailable):  # already decided
            decide_version_proposal(self.db, **self.scope, identity=self.owner, proposal_id=proposals[0]['id'],
                                    accept=False, rationale='x')

    def test_rejection_and_access_fences(self):
        from ruleledger.persistence.versions import VersionUnavailable, decide_version_proposal, list_version_proposals
        self.ingest('sop40', SOP_V40)
        self.ingest('sop31', SOP_V31)  # arrival order does not matter
        proposal = list_version_proposals(self.db, **self.scope, identity=self.owner)[0]
        self.assertEqual((proposal['newer_source_id'], proposal['older_source_id']), ('sop40', 'sop31'))
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='owner' AND source_id='sop31'")
        self.assertEqual(list_version_proposals(self.db, **self.scope, identity=self.owner), [])
        with self.assertRaises(VersionUnavailable):
            decide_version_proposal(self.db, **self.scope, identity=self.owner, proposal_id=proposal['id'],
                                    accept=True, rationale='x')
        self.db.execute("UPDATE revision_access_grants SET revoked_at=NULL WHERE principal_id='owner'")
        decide_version_proposal(self.db, **self.scope, identity=self.owner, proposal_id=proposal['id'],
                                accept=False, rationale='Separate client-specific SOPs')
        self.assertEqual(self.db.execute('SELECT count(*) FROM source_authority').fetchone(), (0,))
        self.assertEqual(list_version_proposals(self.db, **self.scope, identity=self.owner, status='rejected')[0]['rationale'],
                         'Separate client-specific SOPs')


if __name__ == '__main__':
    unittest.main()
