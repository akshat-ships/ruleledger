"""Section structure of canonical blocks across formats (synthetic AP SOP fixtures)."""

import importlib.util
import io
import json
import unittest

from ruleledger.ingestion.blocks import Block
from ruleledger.ingestion.documents import DOCX, PPTX, XLSX, parse_document
from ruleledger.ingestion.structure import annotate, citation_label, heading_label

SOP_TEXT = """AP Standard Operating Procedure v4.0

5 Invoice matching

5.1 Three-way match
Every PO invoice is matched to the PO and the GRN before posting.

5.2 Price tolerance
Excess over the PO price is allowed up to the lower of 1% of line value and Rs 500.
2 days are allowed to resolve a price query.

Part C - Exceptions
Client memos override the general tolerance for that client only.
"""


def sections(blocks):
    return [(b.kind, b.level, b.section, b.content) for b in blocks]


class StructureTests(unittest.TestCase):
    def test_numbered_plain_text_gets_sections_and_values_stay_body(self):
        out = sections(parse_document(SOP_TEXT.encode(), 'text/plain'))
        self.assertIn(('heading', 2, ('5 Invoice matching',), '5.2 Price tolerance'), out)
        self.assertIn(('paragraph', None, ('5 Invoice matching', '5.2 Price tolerance'),
                       'Excess over the PO price is allowed up to the lower of 1% of line value and Rs 500.'), out)
        self.assertIn(('paragraph', None, ('5 Invoice matching', '5.2 Price tolerance'),
                       '2 days are allowed to resolve a price query.'), out)  # a value, not a section
        self.assertIn(('paragraph', None, ('Part C - Exceptions',),
                       'Client memos override the general tolerance for that client only.'), out)

    def test_numbered_step_list_is_not_an_outline(self):
        steps = '\n'.join(f'{n} Step {n}' for n in range(1, 6)) + '\nCheck the GRN.\n'
        self.assertFalse(any(b.kind == 'heading' for b in parse_document(steps.encode(), 'text/plain')))

    def test_markdown_levels(self):
        out = sections(parse_document(b'# TDS\n\n## 194C contractors\n\nRate is 1% for individuals.', 'text/markdown'))
        self.assertEqual(out[-1], ('paragraph', None, ('TDS', '194C contractors'), 'Rate is 1% for individuals.'))

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'docx dependency not installed')
    def test_docx_heading_styles(self):
        from docx import Document
        doc = Document()
        doc.add_heading('Approvals', level=1)
        doc.add_heading('Non-PO invoices', level=2)
        doc.add_paragraph('Budget owner approval is required for every non-PO invoice.')
        doc.add_heading('Payments', level=1)
        doc.add_paragraph('MSME vendors are paid within 45 days.')
        buf = io.BytesIO()
        doc.save(buf)
        out = sections(parse_document(buf.getvalue(), DOCX))
        self.assertIn(('heading', 2, ('Approvals',), 'Non-PO invoices'), out)
        self.assertIn(('paragraph', None, ('Approvals', 'Non-PO invoices'),
                       'Budget owner approval is required for every non-PO invoice.'), out)
        self.assertIn(('paragraph', None, ('Payments',), 'MSME vendors are paid within 45 days.'), out)

    @unittest.skipUnless(importlib.util.find_spec('pptx'), 'pptx dependency not installed')
    def test_pptx_slide_titles(self):
        from pptx import Presentation
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = 'Duplicate check'
        slide.placeholders[1].text = 'Ignore slashes and leading zeros in invoice numbers.'
        buf = io.BytesIO()
        deck.save(buf)
        out = sections(parse_document(buf.getvalue(), PPTX))
        self.assertEqual(out[0][:2], ('heading', 1))
        self.assertEqual(out[1][2], ('Duplicate check',))

    @unittest.skipUnless(importlib.util.find_spec('openpyxl'), 'xlsx dependency not installed')
    def test_spreadsheet_rows_carry_sheet_name(self):
        from openpyxl import Workbook
        book = Workbook()
        book.active.title = 'Approval matrix'
        book.active.append(['Up to', 'Approver'])
        book.active.append(['1000000', 'AP lead'])
        buf = io.BytesIO()
        book.save(buf)
        out = parse_document(buf.getvalue(), XLSX)
        self.assertEqual({b.section for b in out}, {('Sheet: Approval matrix',)})

    def test_html_heading_levels(self):
        page = b'<h1>AP policy</h1><h2>4.1 GRN</h2><p>GRN is required before posting.</p><h2>4.2 Price</h2><p>Lower of 1% and Rs 500.</p>'
        out = sections(parse_document(page, 'text/html'))
        self.assertEqual(out[-1], ('paragraph', None, ('AP policy', '4.2 Price'), 'Lower of 1% and Rs 500.'))

    def test_email_header_is_not_a_section(self):
        mail = b'Subject: 1 Payment run change\nFrom: a@example.com\n\nPayment run moves to Friday.\n'
        body = [b for b in parse_document(mail, 'message/rfc822') if b.locator.startswith('body:')]
        self.assertEqual(body[0].section, ())

    def test_labels(self):
        self.assertEqual(heading_label('4.2 Price tolerance'), ('4.2', 'Price tolerance'))
        self.assertEqual(heading_label('Part C - Exceptions'), ('Part C', 'Exceptions'))
        self.assertEqual(citation_label(('5 Invoice matching', '5.2 Price tolerance')), '§5.2 Price tolerance')
        self.assertEqual(citation_label(('Sheet: Approval matrix',)), 'Sheet: Approval matrix')
        self.assertIsNone(citation_label(()))

    def test_extraction_receives_section_context(self):
        from ruleledger.ingestion.extraction import model_input
        blocks = annotate((Block(0, 'heading', 'line:1', '5.2 Price tolerance'),
                           Block(1, 'paragraph', 'line:2', 'Lower of 1% and Rs 500.')))
        self.assertEqual(json.loads(model_input(blocks))[1]['section'], '5.2 Price tolerance')


if __name__ == '__main__':
    unittest.main()
