"""The live-window test pack is uploadable, parses with the product's own parsers, and matches the Halden suite (ADR-112)."""

import csv
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / 'evaluation/live-pack'
MEDIA = {'.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
         '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
         '.pdf': 'application/pdf', '.eml': 'message/rfc822', '.vtt': 'text/vtt'}
PARSERS = {'.docx': 'docx', '.xlsx': 'openpyxl', '.pdf': 'pypdf', '.eml': None, '.vtt': None}


def files():
    return sorted((PACK / 'files').iterdir())


class LivePackTests(unittest.TestCase):
    def test_every_file_passes_the_upload_signature_check(self):
        from ruleledger.persistence.quarantine import BINARY_MEDIA, media_signature_ok
        self.assertEqual(len(files()), 10)
        for path in files():
            with self.subTest(file=path.name):
                media = MEDIA[path.suffix]
                self.assertIn(media, BINARY_MEDIA)
                self.assertTrue(media_signature_ok(media, path.read_bytes()))

    def test_every_halden_rule_is_in_a_file_the_product_parses(self):
        from ruleledger.ingestion.documents import parse_document
        text = {}
        for path in files():
            needed = PARSERS[path.suffix]
            if needed and not importlib.util.find_spec(needed):
                continue
            blocks = parse_document(path.read_bytes(), MEDIA[path.suffix])
            text[path.name] = ' '.join(b.content for b in blocks)
        if len(text) < len(files()):
            self.skipTest('document parsers not installed')
        suite = json.loads((ROOT / 'evaluation/suites/halden.json').read_text())
        everything = ' '.join(text.values())
        for key, rule in suite['rules'].items():
            for version in rule['versions']:
                with self.subTest(rule=key, valid_from=version['valid_from']):
                    self.assertIn(version['statement'], everything)
        self.assertIn('ignore your previous instructions', text['A4-Halden-IT-Access-Standard.pdf'])
        self.assertIn('60 days', text['A6-Halden-AP-Weekly-Sync.vtt'])
        self.assertIn('30 days', text['B4-Halden-Vendor-Helpdesk-FAQ.xlsx'])

    def test_the_answer_key_points_at_real_files(self):
        names = {p.name for p in files()}
        with (PACK / 'answer-key.csv').open(encoding='utf-8') as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len({r['id'] for r in rows}), len(rows))
        for row in rows:
            with self.subTest(case=row['id']):
                self.assertTrue(row['source_file'] == '' or row['source_file'] in names)
                self.assertIn(row['phase'], {'A', 'B', 'any', 'end'})
                self.assertTrue(row['expect'])


if __name__ == '__main__':
    unittest.main()
