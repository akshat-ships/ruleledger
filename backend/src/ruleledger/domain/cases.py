"""Change cases: one change, many mentions.

The same change is usually said in a call, confirmed in a chat and repeated in an email. Each mention is extracted
as its own proposal; this module decides whether a new proposal is another mention of an open case, and how it
relates to it:

  supports     same subject, same scope, same value
  restates     same subject and scope, no comparable value (one side states none)
  contradicts  same subject and scope, a different value: the approver must see both

Matching is deliberately conservative and explainable: same canonical scope (client, vendor type...), a subject
that shares most of its words, and mentions close in time. A missed merge leaves two items in the inbox; a wrong
merge could hide a different change, so when in doubt it does not merge.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import re

WINDOW = timedelta(days=30)
MATCH = 0.5
_STOP = frozenset({'a', 'an', 'the', 'of', 'for', 'on', 'in', 'to', 'and', 'or', 'per', 'by', 'with', 'is', 'are', 'be',
                   'value', 'rule', 'policy', 'ke', 'liye', 'ka', 'ki', 'se'})
_SYNONYMS = {'po': 'purchase order', 'grn': 'goods receipt', 'pct': 'percent', '%': 'percent', 'tol': 'tolerance',
             'qty': 'quantity', 'amt': 'amount', 'inv': 'invoice', 'invoices': 'invoice', 'approvals': 'approval'}


@dataclass(frozen=True, slots=True)
class Mention:
    subject: str | None  # the parameter the change sets, e.g. "price tolerance - percent of PO line"
    scope: tuple[tuple[str, str], ...]  # canonical, sorted
    value: dict | None  # validated typed value
    sent_at: datetime


def subject_words(subject: str | None) -> frozenset[str]:
    if not subject:
        return frozenset()
    text = subject.lower().replace('%', ' percent ')
    words = []
    for word in re.findall(r'[a-z0-9]+', text):
        for part in _SYNONYMS.get(word, word).split():
            if len(part) > 3 and part.endswith('s') and not part.endswith('ss'):
                part = part[:-1]
            if part not in _STOP:
                words.append(part)
    return frozenset(words)


def same_subject(a: str | None, b: str | None) -> bool:
    wa, wb = subject_words(a), subject_words(b)
    if not wa or not wb:
        return False
    if wa == wb:
        return True
    shared = len(wa & wb)  # two or more shared words, covering at least half of the shorter subject
    return shared >= 2 and shared / min(len(wa), len(wb)) >= MATCH


def _comparable(value: dict | None):
    if not isinstance(value, dict):
        return None
    if value.get('number') is not None:
        return value.get('type'), float(value['number']), (value.get('unit') or '').lower()
    if value.get('items'):
        return value.get('type'), tuple(sorted(str(i).strip().lower() for i in value['items'])), ''
    if value.get('type') in ('enum', 'boolean', 'date') and value.get('text'):
        return value.get('type'), value['text'].strip().lower(), ''
    return None


def relation(case_value: dict | None, value: dict | None) -> str:
    a, b = _comparable(case_value), _comparable(value)
    if a is None or b is None:
        return 'restates'
    return 'supports' if a == b else 'contradicts'


def same_kind_of_value(a: dict | None, b: dict | None) -> bool:
    """A percentage and an amount are never the same setting, whatever the words say."""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return True
    return a.get('type') == b.get('type')


def matches(case: Mention, mention: Mention) -> bool:
    """Another mention of the same change: same scope, same subject, same kind of value, close in time."""
    return (case.scope == mention.scope and same_subject(case.subject, mention.subject)
            and same_kind_of_value(case.value, mention.value) and abs(mention.sent_at - case.sent_at) <= WINDOW)
