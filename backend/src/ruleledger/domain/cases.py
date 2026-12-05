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
_SYNONYMS = {'po': 'purchase order', 'grn': 'goods receipt', 'pct': 'percent', '%': 'percent', 'tol': 'tolerance', 'cap': 'limit',
             'qty': 'quantity', 'amt': 'amount', 'inv': 'invoice', 'invoices': 'invoice', 'approvals': 'approval',
             'mandatory': 'required', 'requires': 'required', 'require': 'required', 'needed': 'required', 'compulsory': 'required',
             'turnaround': 'sla', 'tat': 'sla', 'days': 'day', 'applies': 'apply', 'applicable': 'apply', 'applied': 'apply'}
# Words that appear in many different settings; two subjects sharing only these are not the same setting.
_GENERIC = frozenset({'required', 'allowed', 'invoice', 'percent', 'day', 'working', 'amount', 'number', 'inr', 'rupee', 'client', 'vendor'})


@dataclass(frozen=True, slots=True)
class Mention:
    subject: str | None  # the parameter the change sets, e.g. "price tolerance - percent of PO line"
    scope: tuple[tuple[str, str], ...]  # canonical, sorted
    value: dict | None  # validated typed value
    sent_at: datetime


def _words(subject: str | None, ignore: frozenset[str] = frozenset()) -> list[str]:
    """Content words in order: synonyms expanded, plurals folded, stop words and `ignore` (scope names) removed."""
    if not subject:
        return []
    text = subject.lower().replace('%', ' percent ')
    text = re.sub(r'\bsign[- ]?off\b', 'approval', text)
    words = []
    for word in re.findall(r'[a-z0-9]{2,}', text):
        for part in _SYNONYMS.get(word, word).split():
            if len(part) > 3 and part.endswith('s') and not part.endswith('ss'):
                part = part[:-1]
            if part not in _STOP and part not in ignore and part not in words:
                words.append(part)
    return words


def subject_words(subject: str | None, ignore: frozenset[str] = frozenset()) -> frozenset[str]:
    return frozenset(_words(subject, ignore))


def _head(subject: str | None, ignore: frozenset[str]) -> list[str]:
    """The name of the setting itself: the words before " - " (the extraction prompt's "price tolerance - percent of line value")."""
    return _words(subject.split(' - ', 1)[0] if subject else subject, ignore)


def same_subject(a: str | None, b: str | None, ignore: frozenset[str] = frozenset()) -> bool:
    """The same setting named twice. Words of the scope (a client's name) are ignored. Not the same when
    - each name leads with a qualifier the other never mentions ("price tolerance" / "quantity tolerance");
    - each name's setting ends in a word the other never mentions ("petty cash signature threshold" / "petty cash claim limit");
    - they share only words common to many settings ("required", "invoice", "percent", "amount"), unless one name's
      specific words are all in the other ("IRN required" / "Kestrel IRN mandatory on invoices").
    Otherwise two or more shared words covering at least half of the shorter name."""
    la, lb = _words(a, ignore), _words(b, ignore)
    wa, wb = frozenset(la), frozenset(lb)
    if not wa or not wb:
        return False
    if wa == wb:
        return True
    if la[0] != lb[0] and la[0] not in wb and lb[0] not in wa:
        return False
    ha, hb = _head(a, ignore), _head(b, ignore)
    if ha and hb and ha[-1] != hb[-1] and ha[-1] not in wb and hb[-1] not in wa:
        return False
    specific_a, specific_b = wa - _GENERIC, wb - _GENERIC
    if len(specific_a & specific_b) < 2 and not (specific_a and specific_b and (specific_a <= specific_b or specific_b <= specific_a)):
        return False
    shared = len(wa & wb)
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
    names = frozenset(w for _, value in case.scope for w in re.findall(r'[a-z0-9]+', value.lower()))
    return (case.scope == mention.scope and same_subject(case.subject, mention.subject, names)
            and same_kind_of_value(case.value, mention.value) and abs(mention.sent_at - case.sent_at) <= WINDOW)
