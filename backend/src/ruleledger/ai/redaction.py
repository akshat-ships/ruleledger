"""Redact personal and financial identifiers before text leaves the process.

Ported from the legacy MVP (`app/core/redaction.py`) and extended for Indian finance
operations: PAN, IFSC, bank account (with an account keyword), Aadhaar (Verhoeff
checksum), payment card (Luhn checksum), phone and e-mail. Public business numbers
such as GSTIN are not redacted: the PAN pattern cannot match inside one because of
word boundaries, and amounts with currency symbols or Indian digit grouping are
left alone.

`redact_spans` is reversible by position: a substring the model quotes from the
redacted text can be mapped back to the exact original text, so evidence quotes are
still verified against the stored source. Redacted text is idempotent (redacting it
again changes nothing).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

_CURRENCY = "".join(
    re.escape(chr(c)) for c in range(0x20, 0x10000) if unicodedata.category(chr(c)) == "Sc"
)
_D = r"[\s\-]?"

# Order matters: earlier labels claim their spans first.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PAN", re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")),
    ("IFSC", re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")),
    ("ACCOUNT", re.compile(
        r"(?i)\b(?:account|acct|a/c|ac)\b(?:\s*(?:no\.?|number|#))?[\s:.\-]*(\d[\d \-]{7,20}\d)")),
    ("CARD", re.compile(rf"(?<![\d{_CURRENCY},.])(\d{{4}}(?:{_D}\d{{4}}){{2}}{_D}\d{{1,7}})(?![\d,])")),
    ("AADHAAR", re.compile(rf"(?<![\d{_CURRENCY},.])([2-9]\d{{3}}{_D}\d{{4}}{_D}\d{{4}})(?![\d,])")),
    ("PHONE", re.compile(rf"(?<![\d{_CURRENCY},.])((?:\+91[\s\-]?|0)?[6-9]\d{{4}}[\s\-]?\d{{5}})(?![\d,])")),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
)

_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 2, 3, 4, 0, 6, 7, 8, 9, 5), (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7), (4, 0, 1, 2, 3, 9, 5, 6, 7, 8), (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2), (7, 6, 5, 9, 8, 2, 1, 0, 4, 3), (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 5, 7, 6, 2, 8, 3, 0, 9, 4), (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7), (9, 4, 5, 3, 1, 2, 6, 8, 7, 0), (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5), (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def verhoeff_valid(number: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][int(ch)]]
    return c == 0


def luhn_valid(number: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(number)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def _accept(label: str, value: str) -> bool:
    digits = _digits(value)
    if label == "ACCOUNT":
        return 9 <= len(digits) <= 18
    if label == "CARD":
        return 13 <= len(digits) <= 19 and luhn_valid(digits)
    if label == "AADHAAR":
        return len(digits) == 12 and verhoeff_valid(digits)
    return True


@dataclass(frozen=True)
class Redacted:
    text: str
    counts: dict[str, int]
    # (redacted_start, redacted_end, original_start, original_end) per replaced span
    spans: tuple[tuple[int, int, int, int], ...] = field(default=())
    original: str = ""

    def to_original(self, start: int, end: int) -> str:
        """Original text behind redacted[start:end]; replaced spans are restored whole."""
        if not 0 <= start <= end <= len(self.text):
            raise ValueError("Span outside redacted text")

        def opening(i: int) -> int:
            shift = 0
            for r_start, r_end, o_start, o_end in self.spans:
                if i < r_start:
                    break
                if i < r_end:  # starts inside a marker: include the whole original value
                    return o_start
                shift = o_end - r_end
            return i + shift

        def closing(j: int) -> int:
            shift = 0
            for r_start, r_end, o_start, o_end in self.spans:
                if j <= r_start:
                    break
                if j <= r_end:  # ends inside or at the end of a marker
                    return o_end
                shift = o_end - r_end
            return j + shift

        return self.original[opening(start):closing(end)]

    def find_original(self, quote: str) -> str | None:
        """Map a verbatim quote of the redacted text back to the original, or None."""
        at = self.text.find(quote)
        return None if at < 0 or not quote else self.to_original(at, at + len(quote))


def redact_spans(text: str) -> Redacted:
    claimed: list[tuple[int, int, str]] = []
    for label, pattern in _PATTERNS:
        for m in pattern.finditer(text):
            start, end = (m.start(1), m.end(1)) if m.groups() else (m.start(), m.end())
            if not _accept(label, m.group(1) if m.groups() else m.group(0)):
                continue
            if any(start < c_end and c_start < end for c_start, c_end, _ in claimed):
                continue
            claimed.append((start, end, label))
    claimed.sort()
    out, spans, counts, cursor = [], [], {}, 0
    length = 0
    for start, end, label in claimed:
        out.append(text[cursor:start])
        length += start - cursor
        marker = f"[REDACTED_{label}]"
        spans.append((length, length + len(marker), start, end))
        out.append(marker)
        length += len(marker)
        counts[label] = counts.get(label, 0) + 1
        cursor = end
    out.append(text[cursor:])
    return Redacted("".join(out), counts, tuple(spans), text)


def redact(text: str) -> str:
    return redact_spans(text).text


def contains_sensitive(text: str) -> bool:
    return bool(redact_spans(text).counts)
