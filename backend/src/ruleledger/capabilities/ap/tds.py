"""TDS: section and rate by nature of payment, on the value excluding GST."""

import re

from ruleledger.capabilities.base import CalcResult, InvalidInput, Step, flag, inr, number, only, pct, text

from . import CONFIG, rule

NATURES = frozenset({'contract_individual_huf', 'contract_other', 'contract_unknown_payee', 'professional',
                     'technical_service', 'rent_plant_machinery', 'rent_land_building', 'goods_purchase',
                     'amc_manpower', 'amc_technical', 'amc_unclear'})


def section_of(r):
    m = re.search(r'\b(19\d[A-Z]?)\b', ' '.join([r.text, *r.items, r.statement]))
    return m.group(1) if m else '?'


def _rate_line(res, rules, key, pan, client, base, label, as_of):
    r = res.cite(rule(rules, 'tds', key, client, as_of))
    rate = r.number
    if not pan:
        rate = max(rate, res.cite(rule(rules, 'tds', 'no_pan_rate', client, as_of)).number)
    amount = round(base * rate / 100, 2)
    res.working.append(Step(f'{label}: section {section_of(r)} at {pct(rate)}', inr(amount)))
    return dict(section=section_of(r), rate=rate, amount=amount, normal_rate=r.number)


def calculate(params, rules):
    only(params, {'nature', 'taxable_value', 'pan_available', 'purchases_before_inr', 'reverse_charge_service', 'client', 'as_of'})
    nature = params.get('nature')
    if nature not in NATURES:
        raise InvalidInput('unknown nature of payment')
    value = number(params, 'taxable_value', minimum=0)
    pan = flag(params, 'pan_available', True)
    before = number(params, 'purchases_before_inr', minimum=0, required=False) or 0.0
    rcm = flag(params, 'reverse_charge_service', False)
    client = text(params, 'client', required=False)
    as_of = params.get('as_of')
    cfg = CONFIG['tds']
    res = CalcResult(family='tds')
    res.working.append(Step('Base (taxable value, GST excluded)', inr(value)))
    nature = cfg['amc'].get(nature, nature)
    if nature == 'unclear':
        res.exception_code, res.next_owner = cfg['unclear_exception'], cfg['route']
        res.decision = f"Section unclear — raise {cfg['unclear_exception']} to the {cfg['route']}"
        return res
    base = value
    if nature == 'goods_purchase':
        r_thr = res.cite(rule(rules, 'tds', 'goods_threshold', client, as_of))
        base = max(0.0, before + value - r_thr.number) - max(0.0, before - r_thr.number)
        res.working.append(Step(f'Taxable excess over {inr(r_thr.number)} in the year', inr(base)))
    if not pan:
        res.working.append(Step('PAN furnished?', 'No — higher of the no-PAN rate and the normal rate'))
    if nature in ('contract', 'contract_unknown_payee'):
        a = _rate_line(res, rules, 'contract_individual_huf', pan, client, base, 'If individual/HUF', as_of)
        b = _rate_line(res, rules, 'contract_other', pan, client, base, 'If company/other', as_of)
        res.decision = (f"Section {a['section']}: {pct(a['rate'])} ({inr(a['amount'])}) if the payee is an individual or HUF, "
                        f"else {pct(b['rate'])} ({inr(b['amount'])})")
        res.result = dict(options=[a, b])
    else:
        line = _rate_line(res, rules, nature, pan, client, base, 'TDS', as_of)
        res.decision = f"Section {line['section']} at {pct(line['rate'])}: {inr(line['amount'])}"
        res.result = line
    if rcm:
        res.exception_code, res.next_owner = cfg['rcm_exception'], cfg['route']
        res.notes.append(f"Reverse-charge service: flag {cfg['rcm_exception']} for the {cfg['route']}.")
    res.passed = True
    return res
