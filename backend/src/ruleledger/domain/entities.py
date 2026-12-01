"""Entity names: normalization and similarity for owner-managed clients, vendors and materials.

Ported from the legacy MVP's entity resolution (`app/graph/entities.py`) without automatic
merging: a wrong merge is worse than a missed one, so the system only suggests likely
duplicates and an owner decides. Legal and generic suffixes do not distinguish names
("Northwind Infra Pvt. Ltd." and "Northwind Infra" are the same name).
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

KINDS = frozenset({'client', 'vendor', 'material', 'cost_centre'})
GENERIC = frozenset({'ltd', 'limited', 'pvt', 'private', 'inc', 'llc', 'llp', 'plc', 'co', 'corp', 'corporation',
                     'company', 'the', 'india', 'team', 'dept', 'department', 'and', '&'})
SUGGEST = 0.85


def normalize_name(name: str) -> str:
    """'Northwind Infra Pvt. Ltd.' -> 'northwind infra'. Raises ValueError for empty names."""
    if not isinstance(name, str):
        raise ValueError('Name must be text')
    text = unicodedata.normalize('NFKC', name).lower().replace('&', ' and ')
    words = [w for w in re.sub(r'[^a-z0-9]+', ' ', text).split() if w not in GENERIC]
    core = ' '.join(words)
    if not core or len(core) > 200:
        raise ValueError('Invalid name')
    return core


def similarity(a: str, b: str) -> float:
    try:
        ca, cb = normalize_name(a), normalize_name(b)
    except ValueError:
        return 0.0
    if ca == cb:
        return 1.0
    wa, wb = ca.split(), cb.split()

    def same(x, y):  # "infra" abbreviates "infrastructure"
        return x == y or (min(len(x), len(y)) >= 4 and (x.startswith(y) or y.startswith(x)))
    matched = sum(1 for x in wa if any(same(x, y) for y in wb))
    token = matched / max(len(wa), len(wb))
    return max(SequenceMatcher(None, ca, cb).ratio(), token)
