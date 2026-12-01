"""Typed claim values and deterministic comparison.

Ported from the legacy MVP (`app/graph/compare.py`). A typed value lets authority
resolution and calculators compare rules without a model. `compare_values` answers
"unknown" whenever it cannot decide from the values alone; callers may then ask an
advisory model judgement, never treat "unknown" as agreement or disagreement.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Mapping
from typing import Any, Literal

Verdict = Literal["same", "different", "narrower", "unknown"]

NUMERIC = frozenset({"percentage", "money", "days", "number"})
TEXTUAL = frozenset({"text", "enum", "boolean", "date"})
TYPES = NUMERIC | TEXTUAL | {"list"}
_KEYS = frozenset({"type", "number", "unit", "text", "items"})
MAX_TEXT = 2000
MAX_ITEMS = 50


class InvalidTypedValue(ValueError):
    pass


def validate_typed_value(value: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return a canonical copy of a typed value, or raise. None means untyped."""
    if value is None:
        return None
    if not isinstance(value, Mapping) or not set(value) <= _KEYS or value.get("type") not in TYPES:
        raise InvalidTypedValue("Unsupported typed value")
    kind = value["type"]
    out: dict[str, Any] = {"type": kind}
    number, unit, text, items = (value.get(k) for k in ("number", "unit", "text", "items"))
    if kind in NUMERIC:
        if isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number):
            raise InvalidTypedValue("Numeric value requires a finite number")
        out["number"] = number
    elif number is not None:
        raise InvalidTypedValue("Only numeric types carry a number")
    if unit is not None:
        if not isinstance(unit, str) or not unit.strip() or len(unit) > 40:
            raise InvalidTypedValue("Invalid unit")
        out["unit"] = unit.strip()
    if text is not None:
        if not isinstance(text, str) or len(text) > MAX_TEXT:
            raise InvalidTypedValue("Invalid text")
        out["text"] = text
    if kind == "list":
        if not isinstance(items, list) or not items or len(items) > MAX_ITEMS or not all(
            isinstance(i, str) and i.strip() and len(i) <= 500 for i in items
        ):
            raise InvalidTypedValue("List value requires items")
        out["items"] = list(items)
    elif items is not None:
        if not isinstance(items, list) or not all(isinstance(i, str) for i in items) or len(items) > MAX_ITEMS:
            raise InvalidTypedValue("Invalid items")
        out["items"] = list(items)
    if kind in TEXTUAL and not (out.get("text") or "").strip() and not out.get("items"):
        raise InvalidTypedValue("Text value requires text")
    return out


def _norm_text(s: str) -> str:
    s = s.lower().replace("per cent", "%").replace("percent", "%")
    s = "".join(
        c if c.isalnum() or c in "%. _" or unicodedata.category(c) == "Sc" else " " for c in s
    )
    s = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", s)  # keep dots only inside numbers ("1.5")
    s = re.sub(r"\s+%", "%", s)
    return re.sub(r"\s+", " ", s).strip()


def _norm_items(items: list[str] | None) -> set[str]:
    return {_norm_text(i).rstrip("s") for i in items or [] if i.strip()}


def compare_values(a: Mapping[str, Any] | None, b: Mapping[str, Any] | None) -> Verdict:
    if not a or not b:
        return "unknown"
    ta, tb = a.get("type"), b.get("type")
    na, nb = a.get("number"), b.get("number")
    if ta in NUMERIC and tb in NUMERIC:
        if na is None or nb is None:
            return "unknown"
        if (a.get("unit") or "").lower() != (b.get("unit") or "").lower():
            return "unknown"  # e.g. days vs working_days: not comparable by number alone
        return "same" if abs(float(na) - float(nb)) < 1e-9 else "different"
    if ta == tb == "list":
        sa, sb = _norm_items(a.get("items")), _norm_items(b.get("items"))
        if not sa or not sb:
            return "unknown"
        # A subset can be a special case or a contradiction; only a judge can tell.
        return "same" if sa == sb else "unknown"
    if ta == tb and ta in ("enum", "boolean", "date"):
        same = _norm_text(str(a.get("text"))) == _norm_text(str(b.get("text")))
        return "same" if same else "different"
    if _norm_text(str(a.get("text", ""))) == _norm_text(str(b.get("text", ""))):
        return "same"
    return "unknown"
