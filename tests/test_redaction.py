"""Redaction before model calls. Ported MVP cases plus Aadhaar, card and reversibility.

Every identifier below is fake and planted for the test.
"""

import unittest

from ruleledger.ai.redaction import contains_sensitive, luhn_valid, redact, redact_spans, verhoeff_valid

PAN = 'ABCDE1234F'
IFSC = 'HDFC0001234'
CARD = '4111 1111 1111 1111'  # public Luhn-valid test number


def aadhaar(prefix='23456789012'):
    """Complete an 11-digit prefix with its Verhoeff check digit."""
    for d in '0123456789':
        if verhoeff_valid(prefix + d):
            return prefix + d
    raise AssertionError('no check digit')


class RedactionTests(unittest.TestCase):
    def test_sensitive_values_are_redacted(self):
        number = aadhaar()
        cases = [
            (f'Supplier PAN is {PAN}.', 'PAN'),
            (f'IFSC {IFSC} for the new account', 'IFSC'),
            ('Please update a/c no. 123456789012 today', 'ACCOUNT'),
            ('Account number: 0012 3456 7890 12', 'ACCOUNT'),
            ('Call me on +91 98765 43210 to verify', 'PHONE'),
            ('Call 9876543210 for verification', 'PHONE'),
            ('reach ravi.k@example.com for details', 'EMAIL'),
            (f'Aadhaar {number[:4]} {number[4:8]} {number[8:]} on file', 'AADHAAR'),
            (f'Card {CARD} used for the advance', 'CARD'),
        ]
        for text, label in cases:
            with self.subTest(text=text):
                result = redact_spans(text)
                self.assertEqual(result.counts, {label: 1})
                self.assertIn(f'[REDACTED_{label}]', result.text)

    def test_business_text_is_untouched(self):
        for text in (
            'Supplier GSTIN 27ABCDE1234F1Z5 is active',  # embeds a PAN but is public
            'Excess ₹2,500 on a ₹1,97,500 line; limit ₹500',
            'Software support ₹4,80,000 at 2% = ₹9,600',
            'Invoice TR/2026/0881/A vs TR/2026/881',
            'Interview 1 [02:30] and Shadowing 10:05',
            'AATO above ₹5 crore; approvals above ₹10 lakh and ₹50 lakh',
            'PO 234567890123 raised for the cement order',  # 12 digits, fails Verhoeff
            'Batch 4111 1111 1111 1112 rejected',  # 16 digits, fails Luhn
        ):
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)
                self.assertFalse(contains_sensitive(text))

    def test_multiple_values_and_idempotence(self):
        text = f'PAN {PAN}, IFSC {IFSC}, a/c 98765432101, phone 9123456780'
        result = redact_spans(text)
        self.assertEqual(result.counts, {'PAN': 1, 'IFSC': 1, 'ACCOUNT': 1, 'PHONE': 1})
        self.assertNotIn(PAN, result.text)
        self.assertEqual(redact(result.text), result.text)
        self.assertEqual(redact_spans(result.text).counts, {})

    def test_quotes_map_back_to_original_text(self):
        text = f'Bank change for vendor {PAN}: credit a/c no. 123456789012 at {IFSC} from 1 April.'
        r = redact_spans(text)
        whole = r.text
        self.assertEqual(r.find_original(whole), text)
        self.assertEqual(r.find_original('from 1 April.'), 'from 1 April.')
        self.assertEqual(r.find_original(f'credit a/c no. [REDACTED_ACCOUNT]'), 'credit a/c no. 123456789012')
        self.assertEqual(r.find_original('[REDACTED_PAN]: credit'), f'{PAN}: credit')
        self.assertEqual(r.find_original('ACTED_IFSC] from'), f'{IFSC} from')  # partial marker restores whole value
        self.assertIsNone(r.find_original('not in the text'))
        self.assertIsNone(r.find_original(''))

    def test_checksums(self):
        self.assertTrue(luhn_valid('4111111111111111'))
        self.assertFalse(luhn_valid('4111111111111112'))
        self.assertTrue(verhoeff_valid(aadhaar()))
        self.assertFalse(verhoeff_valid('234567890123') and verhoeff_valid('234567890124'))


if __name__ == '__main__':
    unittest.main()


class RedactionWiringTests(unittest.TestCase):
    """The model never sees identifiers; evidence quotes still match the stored source."""

    def test_extraction_sends_redacted_text_and_maps_quotes_back(self):
        import json
        from ruleledger.ai.gateway import ModelReply
        from ruleledger.ingestion.blocks import Block
        from ruleledger.ingestion.extraction import extract_proposals

        source = f'Vendor {PAN} bank change: pay a/c no. 123456789012 at {IFSC} from 1 April 2026.'
        seen = []

        class Model:
            model_id = 'fixture'

            def complete(self, system, document):
                seen.append(document)
                content = json.loads(document)[0]['content']
                return ModelReply(json.dumps([dict(kind='rule', statement='Pay the new account from 1 April.',
                    locator='line:1', quote=content, effective_date_hint='2026-04-01')]), 1, 1)

        proposals = extract_proposals(Model(), (Block(0, 'paragraph', 'line:1', source),))
        for secret in (PAN, IFSC, '123456789012'):
            self.assertNotIn(secret, seen[0])
        self.assertEqual(proposals[0].quote, source)  # exact original evidence, not the redacted copy

    def test_bedrock_adapters_redact_at_egress(self):
        import io
        import json
        from types import SimpleNamespace
        from ruleledger.ai.embeddings import BedrockEmbeddingModel, DIMENSIONS
        from ruleledger.ai.gateway import BedrockModel

        class Client:
            meta = SimpleNamespace(region_name='ap-south-1')

            def converse(self, **args):
                self.args = args
                return {'stopReason': 'end_turn', 'output': {'message': {'content': [{'text': '[]'}]}},
                        'usage': {'inputTokens': 1, 'outputTokens': 1}}

            def invoke_model(self, **args):
                self.args = args
                return {'body': io.BytesIO(json.dumps({'embedding': [0.0] * (DIMENSIONS - 1) + [1.0],
                                                       'inputTextTokenCount': 3}).encode())}

        client = Client()
        BedrockModel(client, model_id='m', approved_models=frozenset({'m'}), region='ap-south-1',
                     enabled=True).complete(f'system {PAN}', f'document {CARD}')
        sent = json.dumps(client.args)
        self.assertNotIn(PAN, sent)
        self.assertNotIn(CARD, sent)
        BedrockEmbeddingModel(client, approved_models=frozenset({BedrockEmbeddingModel.model_id}),
                              region='ap-south-1', enabled=True).embed(f'IFSC {IFSC}')
        self.assertNotIn(IFSC, client.args['body'])
