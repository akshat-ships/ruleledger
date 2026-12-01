"""Price tolerance: excess over the PO price vs the lower of a % of line value and a cap.

A line is described either by unit prices and a quantity, or by the PO line value and the excess.
"""

from ruleledger.capabilities.base import CalcResult, InvalidInput, Step, inr, number, only, pct, text

from . import CONFIG, rule

EPS = 1e-9


def calculate(params, rules):
    only(params, {'po_unit_price', 'invoice_unit_price', 'quantity', 'po_line_value', 'excess', 'client', 'as_of'})
    po = number(params, 'po_unit_price', minimum=0, exclusive=True, required=False)
    inv = number(params, 'invoice_unit_price', minimum=0, required=False)
    qty = number(params, 'quantity', minimum=0, exclusive=True, required=False)
    line = number(params, 'po_line_value', minimum=0, exclusive=True, required=False)
    given_excess = number(params, 'excess', minimum=0, required=False)
    client = text(params, 'client', required=False)
    by_units = None not in (po, inv, qty)
    if not by_units and None in (line, given_excess):
        raise InvalidInput('give the PO and invoice unit prices with the quantity, or the PO line value with the excess')
    cfg = CONFIG['price']
    res = CalcResult(family='price')
    r_pct = res.cite(rule(rules, 'price', 'pct', client, params.get('as_of')))
    r_cap = res.cite(rule(rules, 'price', 'cap', client, params.get('as_of')))
    if by_units:
        line_value, per_unit = po * qty, inv - po
        excess = max(0.0, per_unit) * qty
        steps = [Step(f'PO line value ({inr(po)} × {qty:g})', inr(line_value)),
                 Step(f'Excess on line ({inr(max(0.0, per_unit))} × {qty:g})', inr(excess))]
    else:
        line_value, excess, per_unit = line, given_excess, given_excess
        steps = [Step('PO line value (as given)', inr(line_value)), Step('Excess on line', inr(excess))]
    pct_limit = r_pct.number / 100 * line_value
    limit = min(pct_limit, r_cap.number)
    res.working = [*steps, Step(f'{pct(r_pct.number)} of PO line value', inr(pct_limit)), Step('Cap', inr(r_cap.number)),
                   Step('Limit (lower of the two)', inr(limit))]
    if per_unit < 0:
        res.passed, res.decision = True, 'Pass — invoice price is below the PO price; pay the invoice price'
    else:
        res.passed = excess <= limit + EPS
        res.working.append(Step('Excess within limit?', 'Yes' if res.passed else 'No'))
        if res.passed:
            res.decision = 'Pass — excess within the price tolerance'
        else:
            res.decision = 'Hold the line — price variance above tolerance'
            res.exception_code, res.next_owner = cfg['exception'], cfg['next_owner']
    res.result = dict(line_value=line_value, excess=excess, pct_limit=pct_limit, cap=r_cap.number, limit=limit)
    return res
