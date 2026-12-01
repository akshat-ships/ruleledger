"""Approval level by invoice total (including GST); non-PO invoices add the budget owner."""

from ruleledger.capabilities.base import CalcResult, Step, flag, inr, number, only, text

from . import CONFIG, rule


def calculate(params, rules):
    only(params, {'total_incl_gst', 'po_backed', 'client', 'as_of'})
    total = number(params, 'total_incl_gst', minimum=0)
    po_backed = flag(params, 'po_backed', True)
    client = text(params, 'client', required=False)
    roles = CONFIG['approvals']['roles']
    res = CalcResult(family='approvals')
    r_ctl = res.cite(rule(rules, 'approvals', 'controller_above', client, params.get('as_of')))
    r_cfo = res.cite(rule(rules, 'approvals', 'cfo_above', client, params.get('as_of')))
    if total > r_cfo.number:
        level, approver = 'cfo', roles['cfo']
    elif total > r_ctl.number:
        level, approver = 'controller', roles['controller']
    else:
        level, approver = 'none', roles['none']
    approvers = [] if level == 'none' else [approver]
    if not po_backed:
        approvers.append(roles['non_po_extra'])
    res.working = [Step('Invoice total (incl. GST)', inr(total)), Step(f"{roles['controller']} above", inr(r_ctl.number)),
                   Step(f"{roles['cfo']} above", inr(r_cfo.number)), Step('PO-backed', 'Yes' if po_backed else 'No')]
    res.decision = ' + '.join(approvers) if approvers else roles['none']
    res.next_owner = approvers[0] if approvers else None
    res.result = dict(level=level, approvers=approvers)
    return res
