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

    def test_only_bad_items_or_malformed_output_rejects_the_run(self):
        with self.assertRaises(ExtractionRejected):
            extract_with_report(Model([{**GOOD, 'quote': 'invented'}]), (BLOCK,))
        with self.assertRaises(ExtractionRejected):
            extract_with_report(Model({'not': 'a list'}), (BLOCK,))
        self.assertEqual(extract_with_report(Model([]), (BLOCK,)).proposals, ())


if __name__ == '__main__':
    unittest.main()
