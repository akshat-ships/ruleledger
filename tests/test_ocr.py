"""Reading scans and photos (M15): hOCR parsing, layout from OCR lines, confidence, refusal, wiring.

Pure tests use a fake engine. Tests marked `real` run Tesseract and Poppler when installed (CI
document-parsers job installs them) on synthetic page images drawn with Pillow's built-in font.
"""

import importlib.util
import io
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4

from ruleledger.ingestion.blocks import ParseReviewRequired
from ruleledger.ingestion.ocr import OcrLine, OcrPage, checked, parse_hocr, to_page, word_confidences

HAS_PIL = importlib.util.find_spec('PIL') is not None
REAL = HAS_PIL and shutil.which('tesseract') and shutil.which('pdftoppm')

HOCR = """<?xml version="1.0" encoding="UTF-8"?><html><body>
<div class='ocr_page' id='page_1' title='bbox 0 0 1700 2200'>
 <div class='ocr_carea' title="bbox 150 150 900 900"><p class='ocr_par'>
  <span class='ocr_header' title="bbox 150 150 700 206; baseline 0 -10; x_size 46; x_descenders 9; x_ascenders 10">
   <span class='ocrx_word' title='bbox 150 150 400 206; x_wconf 96'>Payment</span>
   <span class='ocrx_word' title='bbox 420 150 700 206; x_wconf 95'><strong>Policy</strong></span>
  </span>
  <span class='ocr_line' title="bbox 150 300 900 330; baseline 0 -6; x_size 26; x_descenders 5; x_ascenders 6">
   <span class='ocrx_word' title='bbox 150 300 300 330; x_wconf 93'>Pay</span>
   <span class='ocrx_word' title='bbox 310 300 400 330; x_wconf 22'>4,00,000</span>
   <span class='ocrx_word' title='bbox 410 300 500 330; x_wconf 91'>&amp; more</span>
  </span>
  <span class='ocr_line' title="bbox 150 360 900 390; baseline 0 -6; x_size 25"></span>
 </p></div></div></body></html>"""


def line(words, baseline, size, conf=95.0):
    return OcrLine(tuple((x0, x1, text, conf) for x0, x1, text in words), baseline, size, conf)


class FakeOcr:
    """Returns prepared pages; records what it was asked to read."""

    def __init__(self, page):
        self.page, self.calls = page, []

    def read_image(self, payload):
        self.calls.append(('image', len(payload)))
        return self.page

    def read_pdf_page(self, payload, number):
        self.calls.append(('pdf', number))
        return self.page


POLICY = OcrPage(1700, 2200, 200.0, (
    line([(150, 700, 'Vendor Payment Policy')], 206, 46),
    line([(150, 600, '1. Approval limits')], 300, 38),
    line([(150, 900, 'Invoices are approved by category.')], 380, 26),
    line([(150, 300, 'Category'), (650, 760, 'Limit')], 460, 27),
    line([(150, 280, 'Travel'), (650, 760, '25,000')], 520, 24),
    line([(150, 280, 'Capex'), (650, 760, '5,00,000')], 580, 26),
    line([(150, 600, '2. Payment terms')], 700, 44),
    line([(150, 900, 'MSME vendors are paid within 45 days.')], 780, 25),
), inked=True)


class HocrTests(unittest.TestCase):
    def test_lines_words_size_baseline_and_confidence(self):
        lines = parse_hocr(HOCR)
        self.assertEqual(len(lines), 2)  # the empty line is dropped
        self.assertEqual([w[2] for w in lines[0].words], ['Payment', 'Policy'])  # header class, nested <strong>
        self.assertEqual((lines[0].baseline, lines[0].x_size), (196.0, 46.0))
        self.assertEqual(parse_hocr(HOCR.replace('x_size 26', 'x_size 40'))[1].x_size, 30.0)  # overshoot capped by the ink box
        self.assertEqual(lines[1].words[2][2], '& more')
        self.assertEqual(word_confidences(OcrPage(1700, 2200, 200, lines, True))['4,00,000'], 22)

    def test_not_hocr_is_refused(self):
        with self.assertRaisesRegex(ParseReviewRequired, 'ocr_failed'):
            parse_hocr('Tesseract error: could not read image')


class LayoutTests(unittest.TestCase):
    def test_same_level_headings_share_a_size_and_table_cells_split(self):
        page = to_page(POLICY)
        sizes = {r.text: r.size for r in page.runs}
        self.assertEqual(sizes['1. Approval limits'], sizes['2. Payment terms'])  # 38 and 44 are one level
        self.assertGreater(sizes['Vendor Payment Policy'], sizes['1. Approval limits'])
        self.assertEqual(len({sizes['Travel'], sizes['Capex'], sizes['Invoices are approved by category.']}), 1)  # body jitter removed
        self.assertIn('25,000', sizes)  # a cell is its own run
        self.assertAlmostEqual(page.width, 612.0)

    def test_parse_document_reads_an_image_with_structure_and_confidence(self):
        from ruleledger.ingestion.documents import parse_document
        blocks = parse_document(b'\x89PNG fake', 'image/png', ocr=FakeOcr(POLICY))
        by_text = {b.content: b for b in blocks}
        self.assertEqual(by_text['1. Approval limits'].level, by_text['2. Payment terms'].level)
        self.assertEqual(by_text['MSME vendors are paid within 45 days.'].section, ('Vendor Payment Policy', '2. Payment terms'))
        self.assertEqual([b.content for b in blocks if b.kind == 'table_row'][-1], '["Capex", "5,00,000"]')
        self.assertTrue(all(b.ocr_confidence == 95 for b in blocks))

    def test_weak_word_lowers_only_its_block(self):
        from ruleledger.ingestion.documents import parse_document
        weak = OcrPage(1700, 2200, 200.0, (line([(150, 900, 'Approval limit')], 206, 26),
                                          OcrLine(((150, 300, 'Pay', 93.0), (310, 400, '4,00,000', 22.0)), 300, 26, 57.5),
                                          line([(150, 900, 'Other vendors within 60 days')], 380, 26)), inked=True)
        blocks = parse_document(b'img', 'image/jpeg', ocr=FakeOcr(weak))
        self.assertEqual({b.content: b.ocr_confidence for b in blocks},
                         {'Approval limit': 95, 'Pay 4,00,000': 22, 'Other vendors within 60 days': 95})

    def test_without_an_engine_scans_need_review(self):
        from ruleledger.ingestion.documents import parse_document
        with self.assertRaisesRegex(ParseReviewRequired, 'image_requires_ocr'):
            parse_document(b'\x89PNG', 'image/png')

    def test_unreadable_and_blank_pages(self):
        self.assertIsNone(checked(OcrPage(100, 100, 200, (), inked=False)))
        with self.assertRaisesRegex(ParseReviewRequired, 'ocr_unreadable'):
            checked(OcrPage(100, 100, 200, (), inked=True))  # marks on the page but no words
        with self.assertRaisesRegex(ParseReviewRequired, 'ocr_unreadable'):
            checked(OcrPage(100, 100, 200, (line([(0, 10, 'xq')], 50, 10, conf=30.0),), inked=True))
        from ruleledger.ingestion.documents import parse_document
        with self.assertRaisesRegex(ParseReviewRequired, 'empty_document'):
            parse_document(b'img', 'image/png', ocr=FakeOcr(OcrPage(100, 100, 200, (), inked=False)))

    @unittest.skipUnless(importlib.util.find_spec('pypdf') and importlib.util.find_spec('pdfminer'), 'PDF dependencies not installed')
    def test_scanned_pdf_page_is_read_and_text_pages_are_not(self):
        from test_pdf_layout import _pdf
        from ruleledger.ingestion.documents import parse_document
        engine = FakeOcr(POLICY)
        blocks = parse_document(_pdf([[('F1', 10, 72, 700, 'Cover note')], []]), 'application/pdf', ocr=engine)
        self.assertEqual(engine.calls, [('pdf', 2)])
        self.assertIsNone(blocks[0].ocr_confidence)  # page 1 had a text layer
        self.assertEqual(blocks[0].content, 'Cover note')
        self.assertTrue(all(b.ocr_confidence == 95 for b in blocks if b.locator.startswith('page:2:')))
        self.assertTrue(any(b.locator.startswith('page:2:') for b in blocks))

    def test_engine_configuration(self):
        from ruleledger.ingestion.ocr import TesseractOcr, ocr_from_env
        with patch.dict(os.environ, {'RULELEDGER_OCR': 'off'}):
            self.assertIsNone(ocr_from_env())
        with patch('ruleledger.ingestion.ocr.shutil.which', return_value=None):
            self.assertIsNone(ocr_from_env())
            with self.assertRaises(ValueError):
                TesseractOcr()
        for bad in ('', 'eng;rm -rf', 'eng+../x', 'e'):
            with self.assertRaises(ValueError):
                TesseractOcr(languages=bad, tesseract='/bin/true')
        self.assertEqual(TesseractOcr(languages='eng+hin', tesseract='/bin/true').languages, 'eng+hin')

    def test_upload_signatures(self):
        from ruleledger.persistence.quarantine import media_signature_ok
        self.assertTrue(media_signature_ok('image/png', b'\x89PNG\r\n\x1a\n....'))
        self.assertTrue(media_signature_ok('image/jpeg', b'\xff\xd8\xff\xe0....'))
        self.assertTrue(media_signature_ok('image/tiff', b'MM\x00*....'))
        self.assertFalse(media_signature_ok('image/png', b'%PDF-1.7'))


def _scan(degrade=False):
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    img = Image.new('L', (1700, 2200), 255)
    draw = ImageDraw.Draw(img)
    body = ImageFont.load_default(size=30)
    draw.text((150, 150), 'Vendor Payment Policy', fill=0, font=ImageFont.load_default(size=56))
    draw.text((150, 260), '1. Approval limits', fill=0, font=ImageFont.load_default(size=44))
    draw.text((150, 340), 'Invoices are approved by category as below.', fill=0, font=body)
    for i, row in enumerate([('Category', 'Limit', 'Approver'), ('Travel', '25,000', 'Manager'),
                             ('Software', '1,00,000', 'CFO'), ('Capex', '5,00,000', 'Board')]):
        for x, cell in zip((150, 650, 1100), row):
            draw.text((x, 420 + i * 60), cell, fill=0, font=body)
    draw.text((150, 720), '2. Payment terms', fill=0, font=ImageFont.load_default(size=44))
    draw.text((150, 800), 'MSME vendors must be paid within 45 days of acceptance.', fill=0, font=body)
    if degrade:
        img = img.rotate(1.5, fillcolor=255, resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(1.2)).resize((1275, 1650))
    return img


@unittest.skipUnless(REAL, 'Tesseract, Poppler or Pillow not installed')
class RealOcrTests(unittest.TestCase):
    def setUp(self):
        from ruleledger.ingestion.ocr import TesseractOcr
        self.ocr = TesseractOcr(languages='eng')

    def test_photo_of_a_policy_page(self):
        from ruleledger.ingestion.documents import parse_document
        out = io.BytesIO()
        _scan().save(out, 'JPEG', quality=75)
        blocks = parse_document(out.getvalue(), 'image/jpeg', ocr=self.ocr)
        text = {b.content: b for b in blocks}
        self.assertEqual(text['Vendor Payment Policy'].kind, 'heading')
        self.assertEqual(text['1. Approval limits'].level, text['2. Payment terms'].level)
        self.assertIn('["Software", "1,00,000", "CFO"]', text)
        self.assertEqual(text['MSME vendors must be paid within 45 days of acceptance.'].section,
                         ('Vendor Payment Policy', '2. Payment terms'))
        self.assertTrue(all(b.ocr_confidence >= 80 for b in blocks))

    def test_scanned_pdf(self):
        from ruleledger.ingestion.documents import parse_document
        out = io.BytesIO()
        _scan().save(out, 'PDF', resolution=200)
        blocks = parse_document(out.getvalue(), 'application/pdf', ocr=self.ocr)
        self.assertIn('MSME vendors must be paid within 45 days of acceptance.', [b.content for b in blocks])
        self.assertTrue(all(b.locator.startswith('page:1:') and b.ocr_confidence for b in blocks))

    def test_degraded_scan_flags_its_doubtful_numbers(self):
        from ruleledger.ingestion.documents import parse_document
        out = io.BytesIO()
        _scan(degrade=True).save(out, 'JPEG', quality=50)
        blocks = parse_document(out.getvalue(), 'image/jpeg', ocr=self.ocr)
        truth = {'25,000', '1,00,000', '5,00,000', '45', '1.', '2.'}
        misread = [b for b in blocks if any(c.isdigit() for c in b.content)
                   and not {t.strip('.,:;"[]') for t in b.content.split() if any(c.isdigit() for c in t)} <= {t.strip('.,:;') for t in truth}]
        for b in misread:
            self.assertLess(b.ocr_confidence, 80, b.content)  # a misread amount is never presented as sure
        self.assertTrue(any(b.ocr_confidence >= 80 for b in blocks))

    def test_noise_is_refused_and_hostile_images_are_bounded(self):
        from PIL import Image
        from ruleledger.ingestion.documents import parse_document
        out = io.BytesIO()
        Image.effect_noise((1200, 1600), 120).point(lambda v: 0 if v < 100 else 255).save(out, 'PNG')
        with self.assertRaisesRegex(ParseReviewRequired, 'ocr_unreadable'):
            parse_document(out.getvalue(), 'image/png', ocr=self.ocr)
        bomb = io.BytesIO()
        Image.new('1', (9000, 9000), 1).save(bomb, 'PNG')  # 81 MP in a few kB
        with self.assertRaisesRegex(ParseReviewRequired, 'invalid_image|image_too_large'):
            parse_document(bomb.getvalue(), 'image/png', ocr=self.ocr)
        with self.assertRaisesRegex(ParseReviewRequired, 'invalid_image'):
            parse_document(b'\x89PNG\r\n\x1a\nnot really', 'image/png', ocr=self.ocr)


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class OcrIntakeDatabaseTests(unittest.TestCase):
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
        self.db.execute("INSERT INTO organizations VALUES ('a','A')")
        self.db.execute("INSERT INTO workspaces VALUES ('a','ap','Accounts payable')")

    def test_scan_is_stored_with_confidence_and_without_engine_waits_for_review(self):
        from ruleledger.ingestion.intake import process_one, register_revision
        register_revision(self.db, organization_id='a', workspace_id='ap', source_id='scan', origin_uri='upload:scan.png',
                          revision_id='r1', media_type='image/png', payload=b'\x89PNG\r\n\x1a\n' + b'x' * 2_000_000)
        self.assertTrue(process_one(self.db, 'a', ocr=FakeOcr(POLICY)))
        rows = self.db.execute("SELECT content,ocr_confidence,section_path FROM canonical_blocks WHERE source_id='scan' ORDER BY ordinal").fetchall()
        self.assertEqual(rows[0][:2], ('Vendor Payment Policy', 95))
        self.assertIn(('MSME vendors are paid within 45 days.', 95, ['Vendor Payment Policy', '2. Payment terms']), rows)
        register_revision(self.db, organization_id='a', workspace_id='ap', source_id='photo', origin_uri='upload:photo.jpg',
                          revision_id='r1', media_type='image/jpeg', payload=b'\xff\xd8\xff photo')
        self.assertTrue(process_one(self.db, 'a'))
        self.assertEqual(self.db.execute("SELECT status FROM ingestion_jobs WHERE source_id='photo'").fetchone(), ('needs_review',))
        with self.assertRaises(Exception):
            self.db.execute("UPDATE canonical_blocks SET ocr_confidence=101 WHERE source_id='scan'")


if __name__ == '__main__':
    unittest.main()
