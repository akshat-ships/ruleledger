"""Quantity tolerance: no excess over GRN, unless a client rule allows it for listed materials."""

import re

from ruleledger.capabilities.base import CalcResult, RuleNotFound, Step, day, inr, number, only, pct, text

from . import CONFIG, rule

EPS = 1e-9


def _norm(s):
    return re.sub(r'[^a-z ]+', ' ', s.lower()).replace('  ', ' ').strip().rstrip('s')


def _listed(material, items):
    m = _norm(material)
    return any(m and (m in _norm(i) or _norm(i) in m) for i in items if _norm(i))


def calculate(params, rules):
    only(params, {'grn_quantity', 'invoice_quantity', 'unit_price', 'material', 'client', 'invoice_date'})
    grn = number(params, 'grn_quantity', minimum=0, exclusive=True)
    inv = number(params, 'invoice_quantity', minimum=0)
    price = number(params, 'unit_price', minimum=0)
    material = text(params, 'material')
    client = text(params, 'client', required=False)
    when = day(params, 'invoice_date', required=False)
    cfg = CONFIG['quantity']
    res = CalcResult(family='quantity')
    excess_qty = max(0.0, inv - grn)
    excess_value, excess_pct = excess_qty * price, excess_qty / grn * 100
    res.working = [Step('GRN quantity', f'{grn:g}'), Step('Invoice quantity', f'{inv:g}'),
                   Step('Excess quantity', f'{excess_qty:g} ({excess_pct:.2f}%)'), Step('Excess value', inr(excess_value))]
    r_pct = res.cite(rule(rules, 'quantity', 'pct', client, when))
    if excess_qty == 0:
        res.passed, res.decision = True, 'Pass — invoice quantity does not exceed the GRN (any balance stays open)'
        return res
    allowed = False
    if r_pct.number > 0 and r_pct.client:
        try:
            r_mat = res.cite(rule(rules, 'quantity', 'materials', client, when))
            r_cap = res.cite(rule(rules, 'quantity', 'cap_value', client, when))
        except RuleNotFound as exc:
            raise RuleNotFound(f'client quantity tolerance is incomplete: {exc}') from exc
        listed = _listed(material, r_mat.items or [r_mat.text])
        res.working += [Step(f'Material covered by the {r_pct.client} rule?', 'Yes' if listed else 'No'),
                        Step('Tolerance', f'{pct(r_pct.number)} of GRN quantity, max {inr(r_cap.number)}')]
        allowed = listed and excess_pct <= r_pct.number + EPS and excess_value <= r_cap.number + EPS
    else:
        res.working.append(Step('Tolerance', 'None'))
    res.passed = allowed
    if allowed:
        res.decision = "Pass — within the client's bulk-material tolerance"
    else:
        res.decision = 'Hold — invoice quantity above GRN'
        res.exception_code, res.next_owner = cfg['exception'], cfg['next_owner']
    res.result = dict(excess_qty=excess_qty, excess_value=excess_value, excess_pct=excess_pct)
    return res
