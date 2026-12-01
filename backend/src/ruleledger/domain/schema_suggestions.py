"""Suggested catalog topics and labels from extracted parameters (advisory only).

Ported in spirit from the legacy MVP's schema induction and evolution (`app/graph/induce.py`,
`evolve.py`), without a model step and without creating anything: extraction names the
parameter each proposed rule sets; unmapped proposals are grouped by that parameter and an
owner decides whether to register a catalog rule for it.
"""

from __future__ import annotations

import re

from ruleledger.domain.intelligence import normalize_label

_SPLIT = re.compile(r'\s+[-–—:/]\s+|\s*:\s+')


def split_parameter(parameter: str) -> tuple[str, str]:
    """'price tolerance - percent of line value' -> ('Price tolerance', 'percent of line value')."""
    parts = [p.strip() for p in _SPLIT.split(parameter.strip(), maxsplit=1) if p.strip()]
    topic, label = (parts[0], parts[1]) if len(parts) == 2 else (parameter.strip(), 'rule')
    return topic[:1].upper() + topic[1:], label


def parameter_key(parameter: str) -> str:
    return normalize_label(parameter)
