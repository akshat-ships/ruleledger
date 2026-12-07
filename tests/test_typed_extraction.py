"""Typed extraction: values, scope hints, parameters, and per-item tolerance (no model calls)."""

import json
import unittest

from ruleledger.ai.gateway import ModelReply
from ruleledger.ingestion.blocks import Block
from ruleledger.ingestion.extraction import ExtractionRejected, extract_with_report

BLOCK = Block(0, 'paragraph', 'line:4', 'For Northwind, quantity excess on bulk cement is allowed up to 5% of GRN quantity.',
              section=('6 Quantity tolerance',))
GOOD = dict(kind='rule', statement='Northwind bulk cement quantity tolerance is 5% of GRN quantity.', locator='line:4',
            quote='quantity excess on bulk cement is allowed up to 5% of GRN quantity', effective_date_hint=None,
            parameter='quantity tolerance - percent of GRN', scope={'Client': 'Northwind'},
            typed_value={'type': 'percentage', 'number': 5, 'unit': '%', 'text': '5% of GRN quantity'})


class Model:
    model_id = 'fixture'

    def __init__(self, rows):
        self.rows = rows

    def complete(self, system, document):
        self.document = document
        return ModelReply(json.dumps(self.rows), 1, 1)


class TypedExtractionTests(unittest.TestCase):
    def test_typed_value_scope_and_parameter(self):
        model = Model([GOOD])
        result = extract_with_report(model, (BLOCK,))
        p = result.proposals[0]
        self.assertEqual(p.typed_value, {'type': 'percentage', 'number': 5, 'unit': '%', 'text': '5% of GRN quantity'})
        self.assertEqual(p.scope, (('client', 'Northwind'),))
        self.assertEqual(p.parameter, 'quantity tolerance - percent of GRN')
        self.assertEqual(result.rejected, 0)
        self.assertEqual(json.loads(model.document)[0]['section'], '6 Quantity tolerance')

    def test_bad_items_are_dropped_not_the_batch(self):
        bad = [
            {**GOOD, 'quote': 'up to 2% of GRN quantity'},                      # not in the source
            {**GOOD, 'typed_value': {'type': 'percentage'}},                     # number missing
            {**GOOD, 'scope': {'client': ['Northwind']}},                        # scope values must be text
            {**GOOD, 'scope': {f'k{i}': 'v' for i in range(5)}},                 # too many dimensions
            {**GOOD, 'approved': True},                                          # unknown key
            {**GOOD, 'parameter': ''},
            'not an object',
        ]
        result = extract_with_report(Model([GOOD, *bad]), (BLOCK,))
        self.assertEqual((len(result.proposals), result.rejected), (1, len(bad)))

    def test_older_shape_without_optional_keys_still_works(self):
        row = {k: GOOD[k] for k in ('kind', 'statement', 'locator', 'quote', 'effective_date_hint')}
        p = extract_with_report(Model([row]), (BLOCK,)).proposals[0]
        self.assertEqual((p.typed_value, p.scope, p.parameter), (None, (), None))

    def test_only_bad_items_is_a_report_of_drops_but_malformed_output_rejects_the_run(self):
        result = extract_with_report(Model([{**GOOD, 'quote': 'invented'}]), (BLOCK,))  # ADR-105: kept for the owner
        self.assertEqual((result.proposals, result.rejected, result.drops[0].reason), ((), 1, 'evidence'))
        with self.assertRaises(ExtractionRejected):
            extract_with_report(Model({'not': 'a list'}), (BLOCK,))
        self.assertEqual(extract_with_report(Model([]), (BLOCK,)).proposals, ())


if __name__ == '__main__':
    unittest.main()


class EffectivePhraseTests(unittest.TestCase):
    CHAT = Block(0, 'turn', 'message:41@2026-12-04T10:30:00Z', 'Ravi: From Monday, Northwind ke liye 3% tak chalega.')
    ROW = dict(kind='proposed_change', statement='Northwind price tolerance becomes 3%.', locator='message:41@2026-12-04T10:30:00Z',
               quote='Northwind ke liye 3% tak chalega', effective_date_hint=None)

    def test_phrase_is_kept_only_when_it_is_in_the_message(self):
        kept = extract_with_report(Model([dict(self.ROW, effective_phrase='from monday')]), (self.CHAT,)).proposals[0]
        self.assertEqual(kept.effective_phrase, 'from monday')
        for invented in ('from next week', '', 7, 'x' * 201):
            with self.subTest(phrase=invented):
                dropped = extract_with_report(Model([dict(self.ROW, effective_phrase=invented)]), (self.CHAT,)).proposals[0]
                self.assertIsNone(dropped.effective_phrase)

    def test_resolution_uses_the_message_time_and_zone(self):
        from datetime import date, datetime, timezone
        from ruleledger.domain.dates import time_zone
        from ruleledger.ingestion.proposals import effective
        proposal = extract_with_report(Model([dict(self.ROW, effective_phrase='From Monday')]), (self.CHAT,)).proposals[0]
        when, reference = effective(proposal, time_zone('Asia/Kolkata'), datetime(2026, 12, 20, tzinfo=timezone.utc))
        self.assertEqual((when.date, when.basis), (date(2026, 12, 7), 'resolved'))
        self.assertEqual(reference, datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc))  # the chat message, not the revision
        stated = extract_with_report(Model([dict(self.ROW, effective_date_hint='2027-01-01', effective_phrase='soon')]), (self.CHAT,)).proposals[0]
        self.assertEqual(stated.effective_phrase, None)  # "soon" is not in the message
        when, _ = effective(stated, time_zone('Asia/Kolkata'), datetime(2026, 12, 20, tzinfo=timezone.utc))
        self.assertEqual((when.date, when.basis), (date(2027, 1, 1), 'stated'))
