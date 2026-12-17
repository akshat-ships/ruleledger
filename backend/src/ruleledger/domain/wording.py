"""Is a rewrite only a wording change? (ADR-120, M48b)

An owner may say that a change only touches the wording, so that a chain set to skip wording fixes doesn't apply.
That is a privilege, so it is never taken on someone's word. Ruleledger compares the words that differ between the
current and the new statement; the declaration stands only if none of them can change what the rule means:
numbers, amounts and units; comparisons ("over", "under", "at least", "within"); negations and exceptions ("not",
"never", "unless", "only"); obligations ("must", "may"); "and"/"or"; acronyms (CFO, GRN, PO); and names (a vendor,
a team, a system). Spelling, punctuation, word order and plainer phrasing may change.

Deliberately strict: "PO" to "purchase order" is refused, and the change simply goes through the chain.
"""

from collections import Counter
import re

MEANING_WORDS = frozenset("""
over under above below more less greater fewer least most exceed exceeds exceeding exceeded beyond within upto up
before after until till from by between during maximum minimum max min than equal equals
not no never none nothing nobody without except excluding unless only all any every each either neither nor or and
both other also
must shall should may might can could will would need needs needed required requires require mandatory optional
allowed permitted prohibited forbidden
day week month year hour minute working business calendar quarter
lakh crore thousand hundred million billion percent rs inr usd eur aed sgd gbp
first second third last next previous new old
one two three four five six seven eight nine ten eleven twelve fifteen twenty thirty forty fifty sixty ninety
once twice thrice double triple half quarter single
nahi nahin mat zyada kam tak pehle baad bina sirf
""".split())

# Words that open a sentence with a capital without being a name.
_FUNCTION = frozenset("""
a an the this that these those it its there here they we you he she for in on at of to with as if when where
while once please note per each every all any no some our your their his her
""".split())

_FOLD = {'days': 'day', 'weeks': 'week', 'months': 'month', 'years': 'year', 'hours': 'hour', 'minutes': 'minute',
         'lakhs': 'lakh', 'crores': 'crore', 'thousands': 'thousand', 'hundreds': 'hundred', 'millions': 'million',
         'billions': 'billion', 'quarters': 'quarter', 'percentage': 'percent', 'cannot': 'can'}
_SYMBOL = {'₹': 'rs', '$': 'usd', '€': 'eur', '£': 'gbp', '%': 'percent'}
_BREAKS = frozenset('.:;!?\n')  # a capital after these starts a sentence
_TOKEN = re.compile(r"[₹$€£%]|\d[\d,]*(?:\.\d+)?|[A-Za-z]+|[.:;!?\n]")


def _words(statement: str):
    """(key, original, at_sentence_start) for each word, number or unit symbol."""
    text = re.sub(r"\bcan't\b", 'can not', statement, flags=re.I)
    text = re.sub(r"\bwon't\b", 'will not', text, flags=re.I)
    text = re.sub(r"\bcannot\b", 'can not', text, flags=re.I).replace("n't", ' not')
    start, out = True, []
    for token in _TOKEN.findall(text):
        if token in _BREAKS:
            start = True
            continue
        if token[0].isdigit():
            number = token.replace(',', '')
            key = number.rstrip('0').rstrip('.') if '.' in number else number
        elif token in _SYMBOL:
            key = _SYMBOL[token]
        else:
            key = _FOLD.get(token.lower(), token.lower())
        out.append((key, token, start))
        start = False
    return out


def meaning_difference(old: str, new: str) -> str | None:
    """None when only the wording differs; otherwise a short account of the first meaning-bearing differences."""
    before, after = _words(old), _words(new)
    removed = Counter(k for k, _, _ in before) - Counter(k for k, _, _ in after)
    added = Counter(k for k, _, _ in after) - Counter(k for k, _, _ in before)
    seen = before + after

    def meaningful(key):
        if key[0].isdigit() or key in MEANING_WORDS:
            return True
        for k, original, at_start in seen:
            if k != key:
                continue
            if len(original) > 1 and original.isupper():
                return True  # an acronym: CFO, GRN, PO
            if original[0].isupper() and (not at_start or key not in _FUNCTION):
                return True  # a name: a vendor, a team, a system
        return False

    gone = sorted(k for k in removed.elements() if meaningful(k))
    new_ = sorted(k for k in added.elements() if meaningful(k))
    # A spelling fix ("Recieve" to "Receive", "aproval" to "approval") pairs a dropped word with a near-identical added one.
    # Never between two meaning words ("must"/"most", "hour"/"four"), numbers or acronyms ("CFO"/"CEO").
    for r in list(removed.elements()):
        for a in list(added.elements()):
            if _spelling_fix(r, a, seen):
                gone = [k for k in gone if k != r] if r in gone else gone
                new_ = [k for k in new_ if k != a] if a in new_ else new_
                added[a] -= 1
                break
    show = lambda keys: ' '.join(_display(k, seen) for k in keys[:3])
    if gone and new_:
        return f'"{show(gone)}" becomes "{show(new_)}"'
    if gone:
        return f'"{show(gone)}" is dropped'
    if new_:
        return f'"{show(new_)}" is added'
    return None


def _spelling_fix(old, new, seen):
    if min(len(old), len(new)) < 4 or old[0].isdigit() or new[0].isdigit() or (old in MEANING_WORDS and new in MEANING_WORDS):
        return False
    if any(k in (old, new) and len(original) > 1 and original.isupper() for k, original, _ in seen):
        return False
    return _distance(old, new) <= 2


def _distance(a, b):
    """Edit distance, with a swap of two neighbouring letters counted once ("recieve")."""
    rows = [list(range(len(b) + 1))]
    for i, ca in enumerate(a, 1):
        row = [i]
        for j, cb in enumerate(b, 1):
            cost = min(rows[-1][j] + 1, row[j - 1] + 1, rows[-1][j - 1] + (ca != cb))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cost = min(cost, rows[-2][j - 2] + 1)
            row.append(cost)
        rows.append(row)
    return rows[-1][-1]


def _display(key, seen):
    return next((original for k, original, _ in seen if k == key), key)
