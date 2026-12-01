"""AP calculator boundary tests, ported from the legacy MVP (tests/plugins/test_ap_calculators.py).

Rules come from a fake lookup holding SOP v4.0 / client memo values as test data; the
calculators themselves contain no thresholds. No database or model is used.
"""

import unittest
from datetime import date

from ruleledger.capabilities.ap import run
from ruleledger.capabilities.ap.duplicate import read_normalisation
from ruleledger.capabilities.base import InvalidInput, RuleNotFound, RuleValue

LAKH, CRORE = 100_000, 10_000_000
MEMO_TO = date(2027, 3, 31)


def rv(parameter, number=None, text='', items=None, client=None, vtype='number', until=None):
    return RuleValue(parameter=parameter, version_id=f'v:{parameter}:{client}', claim_id=f'c:{parameter}',
                     statement=text or str(number), value={'type': vtype, 'number': number, 'text': text, 'items': items},
                     scope={'client': client} if client else {}, valid_to=until)


GENERAL = {r.parameter: r for r in (
    rv('price_tolerance.pct_of_line', 1), rv('price_tolerance.cap_inr', 500),
    rv('quantity_tolerance.pct', 0, 'none'),
    rv('approvals.controller_above', 10 * LAKH), rv('approvals.cfo_above', 50 * LAKH),
    rv('einvoice.aato_threshold', 5 * CRORE),
    rv('msme.max_term_days', 45), rv('msme.no_agreement_days', 15), rv('payments.default_term_days', 60),
    rv('payments.run_days', items=['Tuesday', 'Friday'], text='Tuesday and Friday', vtype='list'),
    rv('payments.cutoff', text='1 pm on the previous working day', vtype='text'),
    rv('tds.no_pan_rate', 20), rv('tds.goods_purchase_threshold_inr', 50 * LAKH),
    rv('tds.rate_contract_individual_huf', 1, '194C'), rv('tds.rate_contract_other', 2, '194C'),
    rv('tds.rate_professional', 10, '194J'), rv('tds.rate_technical_service', 2, '194J'),
    rv('tds.rate_rent_plant_machinery', 2, '194I'), rv('tds.rate_rent_land_building', 10, '194I'),
    rv('tds.rate_goods_purchase', 0.1, '194Q'),
    rv('duplicate_check.normalisation_rules', text='remove spaces, slashes, hyphens and leading zeros, and drop a '
       'trailing suffix of /A, /R or -REV', vtype='text'),
    rv('duplicate_check.match_criteria', text='supplier GSTIN and normalised number match, or supplier, invoice date '
       'and total amount (within ₹1) match', vtype='text'),
)}
INFRA = {r.parameter: r for r in (
    rv('quantity_tolerance.pct', 5, client='infra', until=MEMO_TO),
    rv('quantity_tolerance.cap_value_inr', 25_000, client='infra', until=MEMO_TO),
    rv('quantity_tolerance.materials', client='infra', vtype='list', items=['cement', 'reinforcement steel', 'sand', 'aggregates'],
       until=MEMO_TO),
)}


class FakeRules:
    """Client rule first, then general; expiry applied on as_of like the database lookup."""

    def get(self, parameter, client=None, as_of=None):
        if client == 'infra' and parameter in INFRA:
            r = INFRA[parameter]
            if not (as_of and r.valid_to and as_of > r.valid_to):
                return r
        if parameter in GENERAL:
            return GENERAL[parameter]
        raise RuleNotFound(parameter)


def calc(family, rules=None, **params):
    return run(family, params, rules or FakeRules())


class PriceTests(unittest.TestCase):
    def test_cap_applies(self):
        r = calc('price', po_unit_price=395, invoice_unit_price=400, quantity=500)
        self.assertEqual((r.result['excess'], r.result['limit']), (2500, 500))
        self.assertAlmostEqual(r.result['pct_limit'], 1975)
        self.assertEqual((r.passed, r.exception_code), (False, 'PRICE_VAR'))
        self.assertTrue({'Cap', 'Limit (lower of the two)'} <= {s.label for s in r.working})

    def test_boundaries_and_lower_of_two(self):
        self.assertTrue(calc('price', po_unit_price=1000, invoice_unit_price=1001, quantity=500).passed)  # 500 vs 500
        r = calc('price', po_unit_price=300, invoice_unit_price=304.6, quantity=100)  # 1% = 300 < 500
        self.assertAlmostEqual(r.result['limit'], 300)
        self.assertFalse(r.passed)

    def test_invoice_below_po(self):
        r = calc('price', po_unit_price=400, invoice_unit_price=390, quantity=10)
        self.assertTrue(r.passed)
        self.assertIn('invoice price', r.decision)
        self.assertIsNone(r.exception_code)

    def test_line_value_form_and_citations(self):
        r = calc('price', po_line_value=12_000, excess=340)
        self.assertEqual((r.passed, r.result['limit']), (False, 120))
        self.assertTrue(calc('price', po_line_value=140_000, excess=460).passed)
        self.assertEqual({c.parameter for c in r.citations}, {'price_tolerance.pct_of_line', 'price_tolerance.cap_inr'})
        with self.assertRaises(InvalidInput):
            calc('price', po_line_value=12_000)


class ApprovalTests(unittest.TestCase):
    def test_boundaries(self):
        for total, expected in ((10.00 * LAKH, 'No approval beyond a clean match'), (10.01 * LAKH, 'AP Controller'),
                                (50.00 * LAKH, 'AP Controller'), (50.01 * LAKH, 'Client CFO')):
            with self.subTest(total=total):
                self.assertEqual(calc('approvals', total_incl_gst=total).decision, expected)

    def test_non_po_adds_budget_owner(self):
        self.assertEqual(calc('approvals', total_incl_gst=30 * LAKH, po_backed=False).result['approvers'],
                         ['AP Controller', 'Budget owner'])
        self.assertEqual(calc('approvals', total_incl_gst=2 * LAKH, po_backed=False).result['approvers'], ['Budget owner'])


class EinvoiceTests(unittest.TestCase):
    def test_threshold_is_exceeded_not_equal(self):
        self.assertTrue(calc('einvoice', aato=5.0 * CRORE, has_irn=False).passed)
        self.assertTrue(calc('einvoice', aato=4.8 * CRORE, has_irn=True).passed)
        r = calc('einvoice', aato=45 * CRORE, has_irn=False)
        self.assertEqual((r.passed, r.exception_code), (False, 'IRN_MISSING'))
        self.assertIn('pay nothing', r.decision)


class MsmeTests(unittest.TestCase):
    def test_due_dates_and_runs(self):
        r = calc('msme', category='micro', acceptance_date='2026-08-01')
        self.assertEqual((r.result['due_date'], r.result['run_date']), ('2026-08-16', '2026-08-14'))  # Sunday -> Friday
        self.assertEqual(calc('msme', category='small', acceptance_date='2026-07-01', agreed_term_days=60,
                              written_agreement=True).result['term_days'], 45)
        r = calc('msme', category='medium', acceptance_date='2026-08-02')
        self.assertEqual((r.result['due_date'], r.result['run_date']), ('2026-10-01', '2026-09-29'))
        for accepted, due in (('2026-07-13', '2026-07-28'), ('2026-07-16', '2026-07-31')):
            r = calc('msme', category='small', acceptance_date=accepted)
            self.assertEqual((r.result['due_date'], r.result['run_date']), (due, due))

    def test_cutoff_and_holiday_note(self):
        r = calc('msme', category='micro', acceptance_date='2026-08-01')
        cutoff = next(s.value for s in r.working if s.label == 'Cut-off')
        self.assertIn('1 pm', cutoff)
        self.assertIn('Thursday 13 August 2026', cutoff)
        self.assertTrue(any('holiday' in n for n in r.notes))


class TdsTests(unittest.TestCase):
    def test_software_support_and_no_pan(self):
        r = calc('tds', nature='technical_service', taxable_value=480_000)
        self.assertEqual((r.result['section'], r.result['rate'], r.result['amount']), ('194J', 2, 9600))
        self.assertEqual(calc('tds', nature='professional', taxable_value=18_000, pan_available=False).result['amount'], 3600)
        self.assertEqual(calc('tds', nature='technical_service', taxable_value=100_000, pan_available=False).result['rate'], 20)

    def test_contracts_amc_and_unclear(self):
        self.assertEqual(calc('tds', nature='contract_individual_huf', taxable_value=100_000).result['rate'], 1)
        self.assertEqual([o['rate'] for o in calc('tds', nature='contract_unknown_payee', taxable_value=100_000).result['options']], [1, 2])
        self.assertEqual(calc('tds', nature='amc_technical', taxable_value=50_000).result['rate'], 2)
        self.assertEqual([o['section'] for o in calc('tds', nature='amc_manpower', taxable_value=50_000).result['options']], ['194C', '194C'])
        cctv = calc('tds', nature='amc_unclear', taxable_value=50_000)
        self.assertEqual((cctv.exception_code, cctv.next_owner), ('TDS_SECTION_UNCLEAR', 'Tax Desk'))

    def test_194q_only_on_excess_and_rcm(self):
        self.assertEqual(calc('tds', nature='goods_purchase', taxable_value=10 * LAKH, purchases_before_inr=30 * LAKH).result['amount'], 0)
        self.assertAlmostEqual(calc('tds', nature='goods_purchase', taxable_value=10 * LAKH,
                                    purchases_before_inr=45 * LAKH).result['amount'], 5 * LAKH * 0.001)
        self.assertEqual(calc('tds', nature='professional', taxable_value=100_000, reverse_charge_service=True).exception_code, 'RCM_REVIEW')


class QuantityTests(unittest.TestCase):
    def qty(self, inv, grn=1000, price=500, material='cement', client='infra', when='2026-11-07'):
        return calc('quantity', grn_quantity=grn, invoice_quantity=inv, unit_price=price, material=material,
                    client=client, invoice_date=when)

    def test_client_memo_limits_materials_and_expiry(self):
        self.assertTrue(self.qty(1049, price=489.8).passed)  # 4.9%, ₹24,000
        self.assertEqual(self.qty(1051, price=100).exception_code, 'QTY_VAR')  # 5.1%
        self.assertEqual(self.qty(1040, price=700).exception_code, 'QTY_VAR')  # ₹28,000 > ₹25,000
        self.assertFalse(self.qty(1010, material='paint').passed)
        self.assertFalse(self.qty(1010, client='retail', material='reinforcement steel').passed)
        self.assertTrue(self.qty(1010, material='steel').passed)
        self.assertFalse(self.qty(1010, when='2027-04-01').passed)  # memo expired
        self.assertTrue(self.qty(900, client='retail').passed)  # short invoicing


class DuplicateTests(unittest.TestCase):
    def test_normalisation_comes_from_the_rule_text(self):
        n = read_normalisation(GENERAL['duplicate_check.normalisation_rules'].text)
        self.assertEqual((set(n.separators), n.leading_zeros, n.suffixes), ({' ', '/', '-'}, True, ['/A', '/R', '-REV']))
        self.assertEqual(n.apply('TR/2026/0881/A'), 'TR2026881')
        self.assertEqual(n.apply('TR/2026/881'), 'TR2026881')
        self.assertEqual((n.apply('INV/0605'), n.apply('INV715-REV')), ('INV605', 'INV715'))

    def test_match_and_rule_change(self):
        r = calc('duplicate', invoice_number='INV/0605', other_invoice_number='INV715-REV')
        self.assertEqual((r.passed, r.exception_code, r.result['match']), (True, None, False))
        r = calc('duplicate', invoice_number='INV148-REV', other_invoice_number='INV/0148')
        self.assertEqual((r.passed, r.exception_code), (False, 'DUP_SUSPECT'))

        class Changed(FakeRules):
            def get(self, parameter, client=None, as_of=None):
                if parameter == 'duplicate_check.normalisation_rules':
                    return rv(parameter, text='remove slashes only', vtype='text')
                return super().get(parameter, client, as_of)
        self.assertFalse(calc('duplicate', Changed(), invoice_number='A/01', other_invoice_number='A1').result['match'])

        class Vague(FakeRules):
            def get(self, parameter, client=None, as_of=None):
                if parameter == 'duplicate_check.normalisation_rules':
                    return rv(parameter, text='numbers are compared carefully', vtype='text')
                return super().get(parameter, client, as_of)
        with self.assertRaises(RuleNotFound):
            calc('duplicate', Vague(), invoice_number='A1', other_invoice_number='A1')


class AsOfTests(unittest.TestCase):
    def test_as_of_text_is_a_date_for_rule_lookup(self):
        seen = []

        class Recording(FakeRules):
            def get(self, parameter, client=None, as_of=None):
                seen.append(as_of)
                return super().get(parameter, client, as_of)
        calc('approvals', Recording(), total_incl_gst=1, as_of='2026-03-15')
        self.assertEqual(set(seen), {date(2026, 3, 15)})
        with self.assertRaises(InvalidInput):
            calc('approvals', total_incl_gst=1, as_of='15 March')


class ContractTests(unittest.TestCase):
    def test_missing_rule_never_defaults(self):
        class Empty:
            def get(self, *a, **k):
                raise RuleNotFound('nothing')
        with self.assertRaises(RuleNotFound):
            calc('price', Empty(), po_unit_price=1, invoice_unit_price=2, quantity=1)

    def test_inputs_are_validated(self):
        for family, params in (('price', {'po_unit_price': -1, 'invoice_unit_price': 2, 'quantity': 1}),
                               ('approvals', {'total_incl_gst': 'lots'}), ('msme', {'category': 'huge', 'acceptance_date': '2026-01-01'}),
                               ('tds', {'nature': 'gift', 'taxable_value': 1}), ('einvoice', {'aato': 1}),
                               ('price', {'po_line_value': 1, 'excess': 1, 'surprise': True}), ('nope', {})):
            with self.subTest(family=family), self.assertRaises(InvalidInput):
                calc(family, **params)

    def test_no_threshold_values_in_capability_code(self):
        """Hard rule: values live in published rules, never in calculator code."""
        import re
        from pathlib import Path
        root = Path(__file__).resolve().parents[1] / 'backend/src/ruleledger/capabilities/ap'
        for path in root.glob('*.py'):
            code = path.read_text()
            for literal in ('500', '45', '15', '60', '1975', '194J', '5000000', '1000000', '0.1'):
                with self.subTest(file=path.name, literal=literal):
                    self.assertIsNone(re.search(rf'(?<![\w.]){re.escape(literal)}(?![\w.])', re.sub(r'""".*?"""', '', code, flags=re.S)))


if __name__ == '__main__':
    unittest.main()
