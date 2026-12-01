"""Question routing and answer-card assembly (no database, stub models)."""

import json
import unittest
from datetime import UTC, datetime

from ruleledger.ai.gateway import ModelReply
from ruleledger.capabilities import ap
from ruleledger.domain.answer_card import answered_card, calculation_card, not_covered_card
from ruleledger.domain.routing import route_question, route_role

CATALOG = {'ap': {c: {'description': ap.DESCRIPTIONS[c], 'inputs': ap.INPUTS[c]} for c in ap.DESCRIPTIONS}}


class Model:
    model_id = 'stub'

    def __init__(self, reply):
        self.reply = reply

    def complete(self, system, document):
        self.document = document
        return ModelReply(self.reply if isinstance(self.reply, str) else json.dumps(self.reply), 1, 1)


class RoutingTests(unittest.TestCase):
    def test_calculation_route_is_validated(self):
        good = {'capability': 'ap', 'calculator': 'price', 'inputs': {'po_line_value': 12000, 'excess': 340, 'client': 'Northwind'}}
        self.assertEqual(route_question(Model(good), 'PO line 12,000, excess 340 for Northwind - OK?', CATALOG), good)
        for reply in ({'capability': None, 'calculator': None, 'inputs': {}},           # a lookup
                      {**good, 'calculator': 'payroll'},                               # not a calculator
                      {**good, 'capability': 'hr'},                                    # not enabled
                      {**good, 'inputs': {'approved': True}},                          # undeclared input
                      {**good, 'inputs': {'excess': {'nested': 1}}},                   # not a scalar
                      {**good, 'extra': 1}, 'not json', ['a']):
            with self.subTest(reply=reply):
                self.assertIsNone(route_question(Model(reply), 'question', CATALOG))
        self.assertIsNone(route_question(Model(good), 'question', {}))  # no capability enabled: never called

    def test_roles(self):
        self.assertEqual(route_role(ap.ROLES, 'Which TDS section for a CCTV AMC?')['role'], 'Tax Desk')
        self.assertEqual(route_role(ap.ROLES, 'Vendor wants to change bank details')['role'], 'Vendor Master team')
        self.assertEqual(route_role(ap.ROLES, 'Who handles this odd case?'),
                         {'role': 'Team Lead', 'reason': 'default owner for process and policy gaps'})
        self.assertIsNone(route_role({}, 'anything'))


T = datetime(2026, 11, 15, tzinfo=UTC)
NEW = {'evidence': [{'source_id': 'sop40', 'revision_id': 'r1', 'locator': 'line:5', 'title': 'AP SOP',
                     'citation': '§5.2 Price tolerance'}], 'scope': {}, 'valid_from': datetime(2026, 4, 1, tzinfo=UTC),
       'valid_to': None,
       'older': [{'version_id': 'v-old', 'statement': 'Up to 2% of line value', 'valid_from': datetime(2023, 7, 1, tzinfo=UTC),
                  'valid_to': datetime(2026, 4, 1, tzinfo=UTC), 'evidence': [{'citation': '§5.2 Price tolerance', 'title': 'AP SOP v3.1'}]}]}


class CardTests(unittest.TestCase):
    def test_answer_card_markers_citations_and_older_versions(self):
        composition = {'status': 'model_verified', 'sentences': [
            {'text': 'Price excess is allowed up to the lower of 1% and Rs 500.', 'citations': [{'version_id': 'v-new', 'statement': 'Lower of 1% and Rs 500'}]}]}
        card = answered_card(question='Price tolerance?', as_of=T, known_at=T, composition=composition, enrichment={'v-new': NEW})
        self.assertEqual(card['rule_text'], 'Price excess is allowed up to the lower of 1% and Rs 500. [1]')
        self.assertEqual((card['citations'][0]['citation'], card['citations'][0]['title']), ('§5.2 Price tolerance', 'AP SOP'))
        old = card['older_sources'][0]
        self.assertEqual((old['statement'], old['superseded_by'], old['label']),
                         ('Up to 2% of line value', 'v-new', 'No longer applies from 2026-04-01; replaced by [1]'))
        self.assertNotIn('v-old', [c['version_id'] for c in card['citations']])  # never cited as current

    def test_calculation_card_routes_exceptions(self):
        calc = {'family': 'price', 'decision': 'Hold the line — price variance above tolerance', 'passed': False,
                'exception_code': 'PRICE_VAR', 'next_owner': 'PO buyer', 'working': [], 'result': {'limit': 120}, 'notes': [],
                'calculation_id': 'c1', 'citations': [{'version_id': 'v-new', 'statement': '1%', 'scope': {}, 'evidence': NEW['evidence']}]}
        card = calculation_card(question='q', as_of=T, known_at=T, calculation=calc, enrichment={'v-new': NEW})
        self.assertEqual(card['rule_text'], 'Hold the line — price variance above tolerance [1]')
        self.assertEqual((card['calculation']['exception_code'], card['route']['role']), ('PRICE_VAR', 'PO buyer'))
        self.assertEqual(len(card['older_sources']), 1)

    def test_not_covered_names_a_role_without_content(self):
        card = not_covered_card(question='CCTV AMC TDS?', as_of=T, route=route_role(ap.ROLES, 'CCTV AMC TDS?'))
        self.assertEqual((card['kind'], card['route']['role']), ('not_covered', 'Tax Desk'))
        self.assertNotIn('citations', card)


if __name__ == '__main__':
    unittest.main()
