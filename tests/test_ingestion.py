import importlib.util
import io
import json
import unittest

from ruleledger.ingestion.blocks import ParseReviewRequired, parse_text
from ruleledger.ingestion.documents import DOCX, XLSX, PPTX, parse_document


class ParserTests(unittest.TestCase):
    def test_markdown_locators(self):
        blocks = parse_text(b'# Policy\n\n- Keep this rule\nDetails', 'text/markdown')
        self.assertEqual([(b.kind,b.locator,b.content) for b in blocks], [
            ('heading','line:1','# Policy'),('list_item','line:3','- Keep this rule'),
            ('paragraph','line:4','Details')])

    def test_plain_text_preserves_lines(self):
        self.assertEqual(parse_text(b'  Text  ', 'text/plain')[0].content, '  Text  ')

    def test_unsupported_and_empty(self):
        for payload,media in ((b'%PDF','application/pdf'),(b'\xff','text/plain'),(b'  ','text/plain'),(b'\x00','text/plain')):
            with self.subTest(media=media), self.assertRaises(ParseReviewRequired):
                parse_text(payload,media)

    def test_csv_rows(self):
        blocks = parse_document(b'Rule,Limit\nApproval,5000\n', 'text/csv')
        self.assertEqual(blocks[1].locator, 'row:2')
        self.assertEqual(json.loads(blocks[1].content), ['Approval','5000'])

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'docx dependency not installed')
    def test_docx_order_and_table(self):
        from docx import Document
        doc = Document()
        doc.add_heading('Policy',1)
        table = doc.add_table(rows=1, cols=2)
        table.cell(0,0).text = 'Deadline'
        table.cell(0,1).text = '30 November'
        doc.add_paragraph('Follow the policy')
        buffer = io.BytesIO()
        doc.save(buffer)
        blocks = parse_document(buffer.getvalue(), DOCX)
        self.assertEqual([b.locator for b in blocks],['paragraph:1','table:1:row:1','paragraph:2'])
        self.assertEqual(json.loads(blocks[1].content),['Deadline','30 November'])

    @unittest.skipUnless(importlib.util.find_spec('openpyxl'), 'xlsx dependency not installed')
    def test_xlsx_cell_and_formula_provenance(self):
        from openpyxl import Workbook
        book = Workbook()
        book.active.title = 'Finance'
        book.active.append(['Limit',5000,'=B1*2'])
        buffer = io.BytesIO()
        book.save(buffer)
        blocks = parse_document(buffer.getvalue(), XLSX)
        self.assertEqual(blocks[0].locator, 'sheet:Finance:row:1')
        self.assertEqual(json.loads(blocks[0].content)['C1'], {'formula':'=B1*2'})

    @unittest.skipUnless(importlib.util.find_spec('pptx'), 'pptx dependency not installed')
    def test_pptx_text_provenance(self):
        from pptx import Presentation
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[0])
        slide.shapes.title.text = 'Approval policy'
        buffer = io.BytesIO()
        deck.save(buffer)
        blocks = parse_document(buffer.getvalue(), PPTX)
        self.assertEqual(blocks[0].locator, 'slide:1:shape:1:paragraph:1')
        self.assertEqual(blocks[0].content, 'Approval policy')

    @unittest.skipUnless(importlib.util.find_spec('pypdf') and importlib.util.find_spec('pdfminer'), 'pdf dependencies not installed')
    def test_pdf_text_and_empty_page(self):
        from pypdf import PdfWriter
        from pypdf.generic import NameObject, DictionaryObject, DecodedStreamObject
        writer = PdfWriter()
        page = writer.add_blank_page(width=612,height=792)
        font = DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):font})})
        stream = DecodedStreamObject()
        stream.set_data(b'BT /F1 12 Tf 50 700 Td (Approval policy) Tj ET')
        page[NameObject('/Contents')] = writer._add_object(stream)
        buffer = io.BytesIO()
        writer.write(buffer)
        blocks = parse_document(buffer.getvalue(), 'application/pdf')
        self.assertEqual(blocks[0].locator,'page:1:line:1')
        self.assertIn('Approval policy',blocks[0].content)
        writer.add_blank_page(width=612,height=792)
        buffer = io.BytesIO()
        writer.write(buffer)
        with self.assertRaises(ParseReviewRequired):
            parse_document(buffer.getvalue(),'application/pdf')
