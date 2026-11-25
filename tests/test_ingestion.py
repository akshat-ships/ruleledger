import unittest

from ruleledger.ingestion.blocks import ParseReviewRequired, parse_text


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
