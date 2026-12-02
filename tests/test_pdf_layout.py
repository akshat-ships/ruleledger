"""Layout-aware PDF parsing: reading order, headings, lists, tables, page furniture."""

import importlib.util
import io
import json
import unittest

from ruleledger.ingestion.blocks import ParseReviewRequired
from ruleledger.ingestion.pdf_layout import Page, Run, layout


def run(x, y, text, size=10.0, bold=False):
    return Run(x, x + 0.5 * size * len(text), y, size, bold, text)


class LayoutRuleTests(unittest.TestCase):
    """Pure rules on text runs; no PDF library needed."""

    def test_headings_paragraphs_lists_and_tables(self):
        page = Page(612, 792, (
            run(72, 720, '5 Payments', 16, True),
            run(72, 690, '5.2 Price tolerance', 13, True),
            run(72, 670, 'Excess over the PO price is allowed up'),
            run(72, 658, 'to 1% of line value.'),
            run(72, 630, '• Capped at Rs 500 per line or the PO tolerance, whichever'),
            run(84, 618, 'is lower.'),
            run(72, 606, '• Above the cap, route to the buyer.'),
            run(72, 580, 'Band'), run(250, 580, 'Approver'),
            run(72, 566, 'Up to 1 lakh'), run(250, 566, 'AP Lead'),
            run(72, 552, 'Above 1 lakh'), run(250, 552, 'AP Controller'),
            run(72, 520, 'Closing text.'),
        ))
        blocks = layout([page])
        self.assertEqual([(k, c, lv) for k, _, c, lv in blocks[:4]], [
            ('heading', '5 Payments', 1), ('heading', '5.2 Price tolerance', 2),
            ('paragraph', 'Excess over the PO price is allowed up to 1% of line value.', None),
            ('list_item', '• Capped at Rs 500 per line or the PO tolerance, whichever is lower.', None)])
        self.assertEqual(blocks[4][0], 'list_item')
        rows = [(loc, json.loads(c)) for k, loc, c, _ in blocks if k == 'table_row']
        self.assertEqual(rows, [('page:1:table:1:row:1', ['Band', 'Approver']), ('page:1:table:1:row:2', ['Up to 1 lakh', 'AP Lead']),
                                ('page:1:table:1:row:3', ['Above 1 lakh', 'AP Controller'])])
        self.assertEqual(blocks[-1][1:3], ('page:1:line:11', 'Closing text.'))
        self.assertEqual(len({loc for _, loc, _, _ in blocks}), len(blocks))  # stable, unique locators

    def test_wrapped_text_rows_keep_every_line(self):
        rows = ('Nature | Section | Rate', 'Rent of land or building | 194I | 10%',
                'Purchase of goods above Rs 50 lakh in the financial year | 194Q', '| 0.1%', 'Short row | x | y')
        page = Page(612, 792, tuple(run(60, 700 - 13 * i, text, 9) for i, text in enumerate(rows)))
        blocks = layout([page])
        self.assertEqual([json.loads(c) for k, _, c, _ in blocks if k == 'table_row'][2],
                         ['Purchase of goods above Rs 50 lakh in the financial year', '194Q', '0.1%'])
        self.assertTrue(all(k == 'table_row' for k, _, _, _ in blocks))

    def test_two_columns_read_left_then_right(self):
        page = Page(612, 792, (
            run(72, 700, 'Left column, first line of text'), run(330, 700, 'Right column, first line of text'),
            run(72, 688, 'left column, second line of text'), run(330, 688, 'right column, second line of tex'),
            run(72, 676, 'left column, third and last line'), run(330, 676, 'right column, final line here.'),
        ))
        text = ' '.join(c for _, _, c, _ in layout([page]))
        self.assertLess(text.index('third and last'), text.index('Right column, first'))

    def test_table_across_the_middle_is_not_two_columns(self):
        cells = [('Vendor', 'Terms'), ('Northwind Infra', '30 days'), ('Contoso', '45 days'), ('Fabrikam', '60 days')]
        page = Page(612, 792, tuple(r for i, (a, b) in enumerate(cells) for r in (run(72, 700 - 14 * i, a), run(350, 700 - 14 * i, b))))
        self.assertEqual([json.loads(c) for k, _, c, _ in layout([page]) if k == 'table_row'], [list(c) for c in cells])

    def test_repeated_headers_and_page_numbers_are_dropped(self):
        pages = [Page(612, 792, (run(72, 770, 'Meridian AP SOP v3'), run(72, 400, f'Body text on page {n}.'),
                                 run(300, 20, f'Page {n} of 3'))) for n in (1, 2, 3)]
        self.assertEqual([c for _, _, c, _ in layout(pages)], [f'Body text on page {n}.' for n in (1, 2, 3)])
        two = layout(pages[:2])  # too few pages to call anything furniture
        self.assertIn('Meridian AP SOP v3', [c for _, _, c, _ in two])

    def test_single_wide_gap_line_is_not_a_table(self):
        page = Page(612, 792, (run(72, 700, 'Signed'), run(400, 700, '01 April 2026'), run(72, 670, 'Next paragraph.')))
        self.assertNotIn('table_row', [k for k, _, _, _ in layout([page])])


def _font(base):
    from pypdf.generic import DictionaryObject, NameObject
    return DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject(base), NameObject('/Encoding'): NameObject('/WinAnsiEncoding')})


def _pdf(pages):
    """pages: lists of (font, size, x, y, text); 'W' draws a rotated watermark."""
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    writer = PdfWriter()
    for items in pages:
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject(
            {NameObject('/F1'): _font('/Helvetica'), NameObject('/F2'): _font('/Helvetica-Bold')})})
        ops = []
        for font, size, x, y, text in items:
            text = text.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
            matrix = '0.7 0.7 -0.7 0.7' if font == 'W' else '1 0 0 1'
            ops.append(f'BT /{"F1" if font == "W" else font} {size} Tf {matrix} {x} {y} Tm ({text}) Tj ET')
        stream = DecodedStreamObject()
        stream.set_data('\n'.join(ops).encode('latin-1'))
        page[NameObject('/Contents')] = writer._add_object(stream)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@unittest.skipUnless(importlib.util.find_spec('pypdf') and importlib.util.find_spec('pdfminer'), 'pdf dependencies not installed')
class PdfDocumentTests(unittest.TestCase):
    def test_sop_pdf_structure_and_citations(self):
        from ruleledger.ingestion.documents import parse_document
        from ruleledger.ingestion.structure import citation_label
        furniture = [('F1', 8, 72, 770, 'Accounts Payable SOP - Internal')]
        pages = [
            furniture + [('F2', 16, 72, 700, '5 Invoice matching'), ('F2', 12, 72, 670, '5.2 Price tolerance'),
                         ('F1', 10, 72, 650, 'Excess over the PO price is allowed up to 1% of line value,'),
                         ('F1', 10, 72, 638, 'capped at Rs 500 per line.'), ('W', 40, 200, 300, 'DRAFT'), ('F1', 8, 290, 30, 'Page 1')],
            furniture + [('F2', 12, 72, 700, '5.3 Approvals'), ('F1', 10, 72, 680, 'Band'), ('F1', 10, 300, 680, 'Approver'),
                         ('F1', 10, 72, 666, 'Up to Rs 1,00,000'), ('F1', 10, 300, 666, 'AP Lead'),
                         ('F1', 10, 72, 652, 'Above Rs 1,00,000'), ('F1', 10, 300, 652, 'AP Controller'), ('F1', 8, 290, 30, 'Page 2')],
            furniture + [('F2', 12, 72, 700, '5.4 Exceptions'), ('F1', 10, 72, 680, '- Duplicate invoices go to the AP Lead.'),
                         ('F1', 8, 290, 30, 'Page 3')],
        ]
        blocks = parse_document(_pdf(pages), 'application/pdf')
        contents = [b.content for b in blocks]
        self.assertNotIn('Accounts Payable SOP - Internal', contents)
        self.assertFalse(any('DRAFT' in c or c.startswith('Page ') for c in contents))
        tolerance = next(b for b in blocks if b.content.startswith('Excess'))
        self.assertEqual(tolerance.content, 'Excess over the PO price is allowed up to 1% of line value, capped at Rs 500 per line.')
        self.assertEqual((tolerance.locator, citation_label(tolerance.section)), ('page:1:line:4', '§5.2 Price tolerance'))
        rows = [b for b in blocks if b.kind == 'table_row']
        self.assertEqual([json.loads(b.content) for b in rows][1], ['Up to Rs 1,00,000', 'AP Lead'])
        self.assertEqual(citation_label(rows[0].section), '§5.3 Approvals')
        bullet = next(b for b in blocks if b.kind == 'list_item')
        self.assertEqual(citation_label(bullet.section), '§5.4 Exceptions')

    def test_scanned_page_needs_ocr(self):
        from ruleledger.ingestion.documents import parse_document
        with self.assertRaisesRegex(ParseReviewRequired, 'ocr'):
            parse_document(_pdf([[('F1', 10, 72, 700, 'Text page')], []]), 'application/pdf')


if __name__ == '__main__':
    unittest.main()
