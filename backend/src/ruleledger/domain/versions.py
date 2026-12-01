"""Which documents are versions of one another, and which one is newer.

Ported from the legacy MVP (`app/ingest/versions.py`). Two sources are versions of one
document when they share a reference code, or (with no codes to compare) when their
titles match once versions and years are removed and their document types agree. The
newer one has the higher version number, else the later effective or document date.
When neither can be decided the pair is not proposed: guessing wrong would retire the
current SOP. The result is a proposal; only the owner's approval changes authority.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from difflib import SequenceMatcher

TITLE_SIMILARITY = 0.85


def version_key(version: str | None) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r'\d+', version or ''))


def normalized_title(title: str | None) -> str:
    """Title without versions, years or punctuation, for matching versions of one document."""
    t = re.sub(r'\b(v(?:ersion)?\.?\s*\d+(?:\.\d+)*|rev(?:ision)?\.?\s*\d+|\d{4}|draft|final)\b', ' ', (title or '').lower())
    return re.sub(r'[^a-z0-9]+', ' ', t).strip()


@dataclass(frozen=True)
class DocumentIdentity:
    source_id: str
    revision_id: str
    title: str | None = None
    version: str | None = None
    ref: str | None = None
    doc_type: str | None = None
    effective: str | None = None  # ISO date
    doc_date: str | None = None  # ISO date


@dataclass(frozen=True)
class VersionMatch:
    newer: DocumentIdentity
    older: DocumentIdentity
    basis: str  # 'reference' or 'title'
    reason: str
    effective_from: str | None


def same_document(a: DocumentIdentity, b: DocumentIdentity) -> str | None:
    if a.source_id == b.source_id:
        return None  # a new revision of one source is not a supersession between sources
    if a.ref and b.ref:
        return 'reference' if a.ref.upper() == b.ref.upper() else None
    if a.doc_type and b.doc_type and a.doc_type != b.doc_type:
        return None
    ta, tb = normalized_title(a.title), normalized_title(b.title)
    if len(ta.split()) >= 2 and SequenceMatcher(None, ta, tb).ratio() >= TITLE_SIMILARITY:  # 'Policy' alone is too generic
        return 'title'
    return None


def _newer(a: DocumentIdentity, b: DocumentIdentity) -> tuple[bool, str] | None:
    va, vb = version_key(a.version), version_key(b.version)
    if va and vb and va != vb:
        return va > vb, f'version {a.version if va > vb else b.version} is later than {b.version if va > vb else a.version}'
    for field in ('effective', 'doc_date'):
        da, db = getattr(a, field), getattr(b, field)
        if da and db and da != db:
            label = 'effective date' if field == 'effective' else 'document date'
            return da > db, f'{label} {max(da, db)} is later than {min(da, db)}'
    return None


def match(a: DocumentIdentity, b: DocumentIdentity) -> VersionMatch | None:
    basis = same_document(a, b)
    if basis is None:
        return None
    decided = _newer(a, b)
    if decided is None:
        return None
    a_newer, why = decided
    newer, older = (a, b) if a_newer else (b, a)
    label = f'{newer.title or newer.source_id}' + (f' v{newer.version}' if newer.version else '')
    return VersionMatch(newer, older, basis,
                        f'Same document by {basis}; {why}. Proposed: {label} supersedes the older source.',
                        newer.effective or newer.doc_date)
