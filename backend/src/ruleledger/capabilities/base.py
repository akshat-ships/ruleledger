"""Shared contract for optional deterministic capabilities (calculators).

Ported from the legacy MVP's plug-in base (`plugins/ap/calc/base.py`, `app/graph/rules.py`).
A calculator is a pure function: validated inputs + a `Rules` lookup -> `CalcResult`. It never
holds a threshold, rate or day count: every value comes from a published rule in force, read
through the workspace's owner-approved bindings. A missing rule, binding or readable value
raises `RuleNotFound`; there is no default and no fallback.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol

_LIST_SEP = re.compile(r'\s*(?:,|;|&|\band\b)\s*', re.I)


class RuleNotFound(LookupError):
    pass


class InvalidInput(ValueError):
    pass


@dataclass(frozen=True)
class RuleValue:
    parameter: str
    version_id: str
    claim_id: str
    statement: str
    value: dict[str, Any]
    scope: dict[str, str] = field(default_factory=dict)
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    evidence: tuple[dict[str, Any], ...] = ()

    @property
    def client(self) -> str | None:
        return self.scope.get('client')

    @property
    def text(self) -> str:
        return str(self.value.get('text') or '')

    @property
    def number(self) -> float:
        n = self.value.get('number')
        if n is not None:
            return float(n)
        # "20% or the applicable rate, whichever is higher": the rule's own single percentage.
        pcts = re.findall(r'(\d+(?:\.\d+)?)\s*(?:%|per ?cent)', self.text, re.I)
        if len(set(pcts)) == 1:
            return float(pcts[0])
        if not pcts and re.match(r'\s*(none|nil|zero)\b', self.text, re.I):
            return 0.0  # "None, except client memos": no tolerance in general
        raise RuleNotFound(f'{self.parameter} has no numeric value')

    @property
    def items(self) -> list[str]:
        """Listed values; a list written as one phrase ("Tuesday and Friday") is split."""
        if self.value.get('items'):
            return [str(i) for i in self.value['items']]
        if (self.value.get('type') or '').lower() not in ('list', 'enum'):
            return []
        parts = [p.strip() for p in _LIST_SEP.split(self.text) if p.strip()]
        return parts if len(parts) > 1 else []


class Rules(Protocol):
    def get(self, parameter: str, client: str | None = None, as_of: date | None = None) -> RuleValue: ...


@dataclass
class Step:
    label: str
    value: str


@dataclass
class CalcResult:
    family: str
    decision: str = ''
    passed: bool | None = None
    exception_code: str | None = None
    next_owner: str | None = None
    working: list[Step] = field(default_factory=list)
    result: dict[str, Any] = field(default_factory=dict)
    citations: list[RuleValue] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def cite(self, rule: RuleValue) -> RuleValue:
        if all(c.version_id != rule.version_id for c in self.citations):
            self.citations.append(rule)
        return rule

    def as_dict(self) -> dict[str, Any]:
        return dict(family=self.family, decision=self.decision, passed=self.passed, exception_code=self.exception_code,
                    next_owner=self.next_owner, working=[dict(label=s.label, value=s.value) for s in self.working],
                    result=self.result, notes=list(self.notes),
                    citations=[dict(parameter=c.parameter, version_id=c.version_id, claim_id=c.claim_id, statement=c.statement,
                                    scope=dict(c.scope), evidence=list(c.evidence)) for c in self.citations])


# ---------------------------------------------------------------- input validation (no pydantic)

def number(params: dict, name: str, *, minimum: float | None = None, exclusive: bool = False,
           required: bool = True) -> float | None:
    value = params.get(name)
    if value is None:
        if required:
            raise InvalidInput(f'{name} is required')
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise InvalidInput(f'{name} must be a number')
    if minimum is not None and (value < minimum or (exclusive and value == minimum)):
        raise InvalidInput(f'{name} must be {">" if exclusive else ">="} {minimum:g}')
    return float(value)


def text(params: dict, name: str, *, required: bool = True) -> str | None:
    value = params.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise InvalidInput(f'{name} must be non-empty text')
    return value.strip()


def flag(params: dict, name: str, default: bool) -> bool:
    value = params.get(name, default)
    if type(value) is not bool:
        raise InvalidInput(f'{name} must be true or false')
    return value


def day(params: dict, name: str, *, required: bool = True) -> date | None:
    value = params.get(name)
    if value is None and not required:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise InvalidInput(f'{name} must be an ISO date') from exc


def only(params: dict, allowed: set[str]) -> None:
    unknown = set(params) - allowed
    if unknown:
        raise InvalidInput(f'unknown inputs: {", ".join(sorted(unknown))}')


# ---------------------------------------------------------------- formatting

def inr(amount: float) -> str:
    """Indian digit grouping: 197500 -> '₹1,97,500'; keeps paise when present."""
    neg = amount < 0
    whole, frac = f'{abs(amount):.2f}'.split('.')
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    s = ','.join([*groups, tail]) if groups else tail
    return f'{"-" if neg else ""}₹{s}' + ('' if frac == '00' else f'.{frac}')


def pct(n: float) -> str:
    return f'{n:g}%'


def fmt_day(d: date) -> str:
    return f'{d:%A} {d.day} {d:%B %Y}'
