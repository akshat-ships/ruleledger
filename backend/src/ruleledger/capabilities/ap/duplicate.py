"""Duplicate check on invoice numbers: the same once normalised by the rule in force?

The normalisation is read from the rule text ("remove spaces, slashes, hyphens and leading
zeros, and drop a trailing suffix of /A, /R or -REV"). A rule this reader cannot understand
raises RuleNotFound rather than falling back to a built-in normalisation.
"""

import re
from dataclasses import dataclass

from ruleledger.capabilities.base import CalcResult, RuleNotFound, Step, only, text

from . import CONFIG, rule

SEPARATOR_WORDS = {'space': ' ', 'slash': '/', 'backslash': '\\', 'hyphen': '-', 'dash': '-', 'dot': '.',
                   'full stop': '.', 'underscore': '_', 'comma': ','}


@dataclass
class Normalisation:
    separators: str
    leading_zeros: bool
    suffixes: list

    def apply(self, value):
        s = value.strip()
        for suf in sorted(self.suffixes, key=len, reverse=True):
            if s.upper().endswith(suf.upper()) and len(s) > len(suf):
                s = s[:-len(suf)]
                break
        parts = re.split(f'[{re.escape(self.separators)}]+', s) if self.separators else [s]
        if self.leading_zeros:  # per segment, so "2026/0881" stays 2026 + 881
            parts = [re.sub(r'(?<!\d)0+(?=\d)', '', p) for p in parts]
        return ''.join(parts).upper()


def read_normalisation(rule_text):
    low = rule_text.lower()
    seps = ''.join(sorted({ch for word, ch in SEPARATOR_WORDS.items() if re.search(rf'\b{word}(e?s)?\b', low)}))
    zeros = bool(re.search(r'\bleading zeros?\b', low))
    suffixes = re.findall(r'(?<![\w/\\-])([/\\-][A-Za-z0-9]+)\b', rule_text) if 'suffix' in low else []
    if not (seps or zeros or suffixes):
        raise RuleNotFound('cannot read the invoice-number normalisation from the rule')
    return Normalisation(seps, zeros, suffixes)


def calculate(params, rules):
    only(params, {'invoice_number', 'other_invoice_number', 'client', 'as_of'})
    first, second = text(params, 'invoice_number'), text(params, 'other_invoice_number')
    client = text(params, 'client', required=False)
    cfg = CONFIG['duplicate']
    res = CalcResult(family='duplicate')
    r_norm = res.cite(rule(rules, 'duplicate', 'normalisation', client, params.get('as_of')))
    r_match = res.cite(rule(rules, 'duplicate', 'match', client, params.get('as_of')))
    norm_text = r_norm.text or r_norm.statement
    norm = read_normalisation(norm_text)
    a, b = norm.apply(first), norm.apply(second)
    same = a == b
    res.working = [Step('Normalisation (rule in force)', norm_text), Step(f'{first} normalised', a),
                   Step(f'{second} normalised', b), Step('Normalised numbers match?', 'Yes' if same else 'No')]
    res.notes = [f'Suspected duplicate when: {r_match.text or r_match.statement}']
    if same:
        res.passed, res.exception_code, res.next_owner = False, cfg['exception'], cfg['next_owner']
        res.decision = f"Suspected duplicate — the normalised numbers match; for the same supplier, raise {cfg['exception']}"
    else:
        res.passed = True
        res.decision = 'Not the same invoice number once normalised; still a suspected duplicate if the other test in the rule matches'
    res.result = dict(normalised=[a, b], match=same)
    return res
