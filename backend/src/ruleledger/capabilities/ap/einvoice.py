"""E-invoice check: required when the supplier's highest turnover exceeds the threshold."""

from ruleledger.capabilities.base import CalcResult, Step, flag, inr, number, only, text

from . import CONFIG, rule


def calculate(params, rules):
    only(params, {'aato', 'has_irn', 'client', 'as_of'})
    aato = number(params, 'aato', minimum=0)
    if 'has_irn' not in params:
        from ruleledger.capabilities.base import InvalidInput
        raise InvalidInput('has_irn is required')
    has_irn = flag(params, 'has_irn', False)
    client = text(params, 'client', required=False)
    res = CalcResult(family='einvoice')
    r_thr = res.cite(rule(rules, 'einvoice', 'threshold', client, params.get('as_of')))
    required = aato > r_thr.number  # "exceeded": equal to the threshold is not required
    res.working = [Step('Highest turnover (AATO)', inr(aato)), Step('E-invoice required above', inr(r_thr.number)),
                   Step('E-invoice required?', 'Yes' if required else 'No'), Step('IRN on the invoice?', 'Yes' if has_irn else 'No')]
    if required and not has_irn:
        res.passed, res.exception_code = False, CONFIG['einvoice']['exception']
        res.decision = 'Not acceptable — return for an e-invoice; pay nothing, including the base value'
        res.next_owner = 'Supplier'
    else:
        res.passed, res.decision = True, 'Acceptable on the e-invoice check'
    res.result = dict(required=required)
    return res
