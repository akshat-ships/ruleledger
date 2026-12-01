"""Payment due date and payment run (MSME terms, run days, cut-off). Assumes no holidays."""

import re
from datetime import timedelta

from ruleledger.capabilities.base import CalcResult, InvalidInput, RuleNotFound, Step, day, flag, fmt_day, number, only, text

from . import CONFIG, rule

WEEKDAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
CATEGORIES = ('micro', 'small', 'medium', 'not_msme')


def run_weekdays(r):
    words = ' '.join([*r.items, r.text]).lower()
    days = sorted({i for i, d in enumerate(WEEKDAYS) if re.search(rf'\b{d}', words)})
    if not days:
        raise RuleNotFound('payment run days are not readable from the rule')
    return days


def last_run_on_or_before(d, weekdays):
    for back in range(7):
        candidate = d - timedelta(days=back)
        if candidate.weekday() in weekdays:
            return candidate
    raise ValueError('no run day in a week')


def previous_working_day(d):
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def calculate(params, rules):
    only(params, {'category', 'acceptance_date', 'agreed_term_days', 'written_agreement', 'client', 'as_of'})
    category = params.get('category')
    if category not in CATEGORIES:
        raise InvalidInput('category must be micro, small, medium or not_msme')
    accepted = day(params, 'acceptance_date')
    agreed = number(params, 'agreed_term_days', minimum=1, required=False)
    written = flag(params, 'written_agreement', False)
    client = text(params, 'client', required=False)
    as_of = params.get('as_of')
    res = CalcResult(family='msme')
    if category in ('micro', 'small'):
        r_max = res.cite(rule(rules, 'msme', 'max_term', client, as_of))
        if written and agreed:
            term, basis = int(min(agreed, r_max.number)), f'agreed {agreed:g} days, capped at {r_max.number:g}'
        else:
            r_none = res.cite(rule(rules, 'msme', 'no_agreement', client, as_of))
            term, basis = int(r_none.number), 'no written agreement'
        res.exception_code = CONFIG['msme']['exception']
    elif agreed:
        term, basis = int(agreed), 'agreed term (normal terms)'
    else:
        r_def = res.cite(rule(rules, 'msme', 'default_term', client, as_of))
        term, basis = int(r_def.number), 'default term (normal terms)'
    due = accepted + timedelta(days=term)
    r_runs = res.cite(rule(rules, 'msme', 'run_days', client, as_of))
    run = last_run_on_or_before(due, run_weekdays(r_runs))
    cutoff_day = previous_working_day(run)
    try:
        r_cut = res.cite(rule(rules, 'msme', 'cutoff', client, as_of))
        cutoff = f'{r_cut.text} → {fmt_day(cutoff_day)}'
    except RuleNotFound:
        cutoff = fmt_day(cutoff_day)
    res.working = [Step('Supplier category', category.replace('_', ' ')), Step('Accepted on', fmt_day(accepted)),
                   Step('Term', f'{term} days ({basis})'), Step('Due date', fmt_day(due)),
                   Step('Payment run (last on or before due)', fmt_day(run)), Step('Cut-off', cutoff)]
    res.passed = True
    res.decision = f'Due {fmt_day(due)}; pay in the {fmt_day(run)} run'
    res.notes.append('Assumes no public holidays.')
    res.result = dict(term_days=term, due_date=due.isoformat(), run_date=run.isoformat())
    return res
