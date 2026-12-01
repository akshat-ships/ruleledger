"""Accounts-payable capability: deterministic AP calculators over published rules.

Ported from the legacy MVP's AP plug-in (`plugins/ap`). Disabled by default per workspace.
`PARAMETERS` are what the calculators read; an owner binds each to a catalog rule (topic and
label) in the workspace. `CONFIG` holds only labels: exception codes, routing roles and which
parameter each calculator step reads. No threshold, rate or day count is held here.
"""

from __future__ import annotations

from ruleledger.capabilities.base import CalcResult, Rules

NAME = 'ap'
TITLE = 'Accounts payable'

PARAMETERS: dict[str, dict[str, str]] = {
    'price_tolerance.pct_of_line': dict(value_type='percentage', description='Percentage of the PO line value an invoice price may exceed'),
    'price_tolerance.cap_inr': dict(value_type='money', description='Absolute cap on the price excess allowed per invoice line'),
    'quantity_tolerance.pct': dict(value_type='percentage', description='Percentage by which invoice quantity may exceed the GRN quantity'),
    'quantity_tolerance.cap_value_inr': dict(value_type='money', description='Maximum value of the quantity excess allowed'),
    'quantity_tolerance.materials': dict(value_type='list', description='Materials the quantity tolerance applies to'),
    'duplicate_check.normalisation_rules': dict(value_type='text', description='How invoice numbers are normalised before the duplicate comparison'),
    'duplicate_check.match_criteria': dict(value_type='text', description='When two invoices count as suspected duplicates'),
    'approvals.controller_above': dict(value_type='money', description='Invoice total incl. GST above which the AP Controller approves'),
    'approvals.cfo_above': dict(value_type='money', description='Invoice total incl. GST above which the client CFO approves'),
    'einvoice.aato_threshold': dict(value_type='money', description='Supplier aggregate annual turnover above which an e-invoice (IRN) is required'),
    'msme.max_term_days': dict(value_type='days', description='Maximum payment term for micro and small enterprises with a written agreement'),
    'msme.no_agreement_days': dict(value_type='days', description='Payment term for micro and small enterprises without a written agreement'),
    'payments.default_term_days': dict(value_type='days', description='Default payment term when nothing else applies'),
    'payments.run_days': dict(value_type='list', description='Weekdays on which the payment run happens'),
    'payments.cutoff': dict(value_type='text', description='Cut-off for an invoice to make a payment run'),
    'tds.no_pan_rate': dict(value_type='percentage', description='TDS rate when the supplier has no valid PAN'),
    'tds.goods_purchase_threshold_inr': dict(value_type='money', description='Yearly purchases from one supplier above which TDS on goods applies'),
    'tds.rate_contract_individual_huf': dict(value_type='percentage', description='TDS rate for contracts paid to an individual or HUF'),
    'tds.rate_contract_other': dict(value_type='percentage', description='TDS rate for contracts paid to a company or other payee'),
    'tds.rate_professional': dict(value_type='percentage', description='TDS rate for professional services'),
    'tds.rate_technical_service': dict(value_type='percentage', description='TDS rate for fees for technical services, including software support'),
    'tds.rate_rent_plant_machinery': dict(value_type='percentage', description='TDS rate for rent of plant, machinery or equipment'),
    'tds.rate_rent_land_building': dict(value_type='percentage', description='TDS rate for rent of land, building or furniture'),
    'tds.rate_goods_purchase': dict(value_type='percentage', description='TDS rate on purchase of goods above the yearly threshold'),
}

CONFIG: dict[str, dict] = {
    'price': dict(rules=dict(pct='price_tolerance.pct_of_line', cap='price_tolerance.cap_inr'), exception='PRICE_VAR',
                  next_owner='PO buyer (amend the PO or obtain a credit note)'),
    'quantity': dict(rules=dict(pct='quantity_tolerance.pct', cap_value='quantity_tolerance.cap_value_inr',
                                materials='quantity_tolerance.materials'), exception='QTY_VAR', next_owner='Requester'),
    'duplicate': dict(rules=dict(normalisation='duplicate_check.normalisation_rules', match='duplicate_check.match_criteria'),
                      exception='DUP_SUSPECT', next_owner='Senior Processor (clears DUP_SUSPECT)'),
    'approvals': dict(rules=dict(controller_above='approvals.controller_above', cfo_above='approvals.cfo_above'),
                      roles=dict(none='No approval beyond a clean match', controller='AP Controller', cfo='Client CFO',
                                 non_po_extra='Budget owner')),
    'msme': dict(rules=dict(max_term='msme.max_term_days', no_agreement='msme.no_agreement_days',
                            default_term='payments.default_term_days', run_days='payments.run_days', cutoff='payments.cutoff'),
                 exception='MSME_DUE'),
    'einvoice': dict(rules=dict(threshold='einvoice.aato_threshold'), exception='IRN_MISSING'),
    'tds': dict(rules=dict(no_pan_rate='tds.no_pan_rate', goods_threshold='tds.goods_purchase_threshold_inr',
                           contract_individual_huf='tds.rate_contract_individual_huf', contract_other='tds.rate_contract_other',
                           professional='tds.rate_professional', technical_service='tds.rate_technical_service',
                           rent_plant_machinery='tds.rate_rent_plant_machinery', rent_land_building='tds.rate_rent_land_building',
                           goods_purchase='tds.rate_goods_purchase'),
                unclear_exception='TDS_SECTION_UNCLEAR', rcm_exception='RCM_REVIEW', route='Tax Desk',
                amc=dict(amc_manpower='contract', amc_technical='technical_service', amc_unclear='unclear')),
}

DESCRIPTIONS = {
    'price': 'invoice price vs PO price on a line: within price tolerance?',
    'quantity': 'invoice quantity vs goods-receipt (GRN) quantity: within quantity tolerance?',
    'approvals': 'who must approve an invoice of a given total value',
    'einvoice': 'is an invoice without an IRN acceptable, given supplier turnover',
    'msme': 'due date and payment run for an MSME supplier invoice',
    'tds': 'TDS section, rate and amount to deduct on an invoice',
    'duplicate': 'are two invoice numbers the same invoice under the duplicate check',
}


# What a router may extract for each calculator (names, meaning). Validation is the calculator's.
INPUTS: dict[str, dict[str, str]] = {
    'price': dict(po_unit_price='PO unit price', invoice_unit_price='invoice unit price', quantity='quantity on the line',
                  po_line_value='PO line value (when unit prices are not given)', excess='price excess on the line',
                  client='client name if stated'),
    'quantity': dict(grn_quantity='goods receipt (GRN) quantity', invoice_quantity='invoiced quantity', unit_price='unit price',
                     material='material or item', client='client name if stated', invoice_date='invoice date, ISO YYYY-MM-DD'),
    'approvals': dict(total_incl_gst='invoice total including GST, in rupees', po_backed='true if backed by a PO, false if not',
                      client='client name if stated'),
    'einvoice': dict(aato='supplier aggregate annual turnover, in rupees', has_irn='true if the invoice has an IRN',
                     client='client name if stated'),
    'msme': dict(category='micro, small, medium or not_msme', acceptance_date='invoice acceptance date, ISO YYYY-MM-DD',
                 agreed_term_days='agreed payment term in days if stated', written_agreement='true if a written agreement exists',
                 client='client name if stated'),
    'tds': dict(nature='one of contract_individual_huf, contract_other, contract_unknown_payee, professional, technical_service, '
                       'rent_plant_machinery, rent_land_building, goods_purchase, amc_manpower, amc_technical, amc_unclear',
                taxable_value='value excluding GST, in rupees', pan_available='false if the supplier has no valid PAN',
                purchases_before_inr='goods only: purchases from this supplier earlier in the year',
                reverse_charge_service='true for a reverse-charge service', client='client name if stated'),
    'duplicate': dict(invoice_number='first invoice number', other_invoice_number='second invoice number',
                      client='client name if stated'),
}

# Topics whose changes default to high risk (an owner's explicit risk setting overrides this).
HIGH_RISK_TERMS = ('bank', 'payment term', 'payment terms', 'tds', 'gst', 'tax', 'vendor master', 'supplier master',
                   'write-off', 'write off')

# Who owns what (ported from the MVP role map); used to route questions nothing approved answers.
ROLES: dict[str, dict] = {
    'senior_processor': dict(name='Senior Processor', topics=('duplicate', 'exception', 'dup_suspect')),
    'team_lead': dict(name='Team Lead', topics=('msme', 'month end', 'queue', 'write-off', 'write off', 'policy', 'process'),
                      default=True),
    'ap_controller': dict(name='AP Controller', topics=('approval', 'approve', 'payment run', 'payment proposal', 'bank change')),
    'tax_desk': dict(name='Tax Desk', topics=('tds', 'gst', 'reverse charge', 'rcm', 'gstin', 'e-invoice', 'einvoice', 'irn',
                                              'itc', 'tax', '194')),
    'vendor_master_team': dict(name='Vendor Master team', topics=('vendor master', 'supplier record', 'bank detail',
                                                                   'bank account', 'new supplier', 'new vendor')),
}


def rule(rules: Rules, family: str, key: str, client: str | None = None, as_of=None):
    from ruleledger.capabilities.base import RuleNotFound
    parameter = CONFIG[family]['rules'].get(key)
    if not parameter:
        raise RuleNotFound(f'{family} maps no rule for {key!r}')
    return rules.get(parameter, client=client, as_of=as_of)


def calculators():
    from . import approvals, duplicate, einvoice, msme, price, quantity, tds
    return {'price': price.calculate, 'quantity': quantity.calculate, 'approvals': approvals.calculate,
            'einvoice': einvoice.calculate, 'msme': msme.calculate, 'tds': tds.calculate, 'duplicate': duplicate.calculate}


def run(family: str, params: dict, rules: Rules) -> CalcResult:
    from ruleledger.capabilities.base import InvalidInput
    from ruleledger.capabilities.base import day
    fn = calculators().get(family)
    if fn is None or not isinstance(params, dict):
        raise InvalidInput('Unknown calculator or inputs')
    if params.get('as_of') is not None:  # rules in force on this date (default: the caller's valid time)
        params = {**params, 'as_of': day(params, 'as_of')}
    return fn(params, rules)
