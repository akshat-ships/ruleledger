"""Section structure for canonical blocks: which heading each block sits under.

Ported from the legacy MVP's structure inference (`app/ingest/segment.py`: heading labels,
heading promotion from numbering). Evidence, in order: explicit headings from the format
(Word heading styles, Markdown, HTML h1-h6, slide titles), then numbering patterns
("4.2 Price tolerance", "Part C - Exceptions") when a document has no explicit headings.
Nothing here knows any company's templates. There is no model step: a document whose
structure cannot be read stays flat, which only costs citation precision.

The result is a section path per block, e.g. ("5 Invoice matching", "5.2 Price tolerance"),
used to cite "§5.2" and to give extraction the context a bare rule line lacks.
"""

from __future__ import annotations

import re
from dataclasses import replace

from ruleledger.ingestion.blocks import Block

MAX_DEPTH = 6
MAX_HEADING_CHARS = 120
_NUMBERED = re.compile(r'^(\d{1,3}(?:\.\d{1,3}){0,4})[.)]?\s+(?=\S)')
_PART = re.compile(
    r'^((?:Part|Section|Chapter|Appendix|Annex|Annexure|Schedule|Module|Article|Clause|Exhibit)'
    r'\s+[A-Z0-9IVXivx]{1,5})\b')
# A number followed by a unit is a value, not a section number ("2 days", "1.5% of line").
_VALUE = re.compile(r'^\d+(?:\.\d+)?\s*(?:%|per\b|days?\b|hours?\b|weeks?\b|months?\b|years?\b|lakh|crore|rs\b|inr\b)', re.I)
_MD = re.compile(r'^(#{1,6})\s+')


def heading_label(text: str) -> tuple[str | None, str]:
    """(label, title): "4.2 Price tolerance" -> ("4.2", "Price tolerance")."""
    if m := _NUMBERED.match(text):
        return m.group(1), text[m.end():].strip()
    if m := _PART.match(text):
        rest = text[m.end():].lstrip(' —–-:.').strip()
        return m.group(1), rest or text
    return None, text


def _numbered_level(text: str) -> int | None:
    if len(text) > MAX_HEADING_CHARS or text.rstrip().endswith(('.', ',', ';', ':')) or _VALUE.match(text):
        return None
    if m := _NUMBERED.match(text):
        return min(m.group(1).count('.') + 1, MAX_DEPTH)
    if _PART.match(text):
        return 1
    return None


def _level(block: Block) -> int | None:
    if block.kind != 'heading':
        return None
    if block.level:
        return min(block.level, MAX_DEPTH)
    if m := _MD.match(block.content):
        return len(m.group(1))
    return _numbered_level(block.content) or 1


def _title(block: Block) -> str:
    return _MD.sub('', block.content).strip()[:MAX_HEADING_CHARS]


def promote_headings(blocks: tuple[Block, ...]) -> tuple[Block, ...]:
    """Without explicit headings, short numbered lines become headings.

    Only when they are a minority of the paragraphs: a numbered list of steps is not a
    section outline.
    """
    if any(b.kind == 'heading' and not b.locator.startswith('header:') for b in blocks):
        return blocks
    candidates = {i: lvl for i, b in enumerate(blocks)
                  if b.kind in ('paragraph', 'list_item') and (lvl := _numbered_level(b.content))}
    paragraphs = sum(1 for b in blocks if b.kind in ('paragraph', 'list_item'))
    if not candidates or len(candidates) > 0.6 * paragraphs:
        return blocks
    return tuple(replace(b, kind='heading', level=candidates[i]) if i in candidates else b
                 for i, b in enumerate(blocks))


def _sheet(locator: str) -> str | None:
    m = re.match(r'^sheet:(.+):row:\d+$', locator)
    return m.group(1) if m else None


def annotate(blocks: tuple[Block, ...]) -> tuple[Block, ...]:
    """Return blocks with heading levels and section paths filled in."""
    blocks = promote_headings(blocks)
    path: list[tuple[int, str]] = []
    out = []
    for b in blocks:
        if b.kind == 'heading' and not b.locator.startswith('header:'):
            level = _level(b)
            path = [p for p in path if p[0] < level] + [(level, _title(b))]
            out.append(replace(b, level=level, section=tuple(t for _, t in path[:-1])))
            continue
        section = tuple(t for _, t in path)
        if not section and (sheet := _sheet(b.locator)):
            section = (f'Sheet: {sheet}',)
        out.append(replace(b, section=section))
    return tuple(out)


def citation_label(section: tuple[str, ...]) -> str | None:
    """"§5.2 Price tolerance" for the innermost numbered section, else its title."""
    if not section:
        return None
    label, title = heading_label(section[-1])
    if label and label[0].isdigit():
        return f'§{label} {title}'.strip()
    return section[-1]
