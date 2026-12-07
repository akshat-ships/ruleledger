"""Document metadata inferred from the document itself, with citable provenance.

Ported from the legacy MVP (`app/ingest/metadata.py`) without its model classifier.
Evidence, strongest first: a header table ("Version | 4.0", "Effective | 1 April 2026"),
"Key: value" lines near the top, e-mail headers, the title heading, then the origin's
file name. Every field records the block locator it came from (or `origin` for the file
name) and a confidence, so an owner can see exactly why the system thinks a document is
"SOP v4.0, effective 1 April 2026". Nothing here changes knowledge or source authority.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from urllib.parse import unquote

from ruleledger.ingestion.blocks import Block
from ruleledger.domain.versions import normalized_title, version_key  # noqa: F401 (re-exported)

HEADER_BLOCKS = 40  # metadata lives at the top of a document
FIELDS = ('title', 'version', 'ref', 'effective', 'doc_date', 'valid_until', 'owner', 'status_hint',
          'supersedes', 'scope', 'doc_type')

_MONTHS = {m: i for i, m in enumerate(('january', 'february', 'march', 'april', 'may', 'june', 'july',
                                        'august', 'september', 'october', 'november', 'december'), 1)}
_MONTHS.update({m[:3]: i for m, i in list(_MONTHS.items())})
_MONTHS['sept'] = 9
_MON = r'(january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)'
_DATES = (
    (re.compile(rf'\b(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MON}\.?,?\s+(\d{{4}})\b', re.I), 'dmy'),
    (re.compile(rf'\b{_MON}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b', re.I), 'mdy'),
    (re.compile(r'\b(\d{4})-(\d{2})-(\d{2})\b'), 'iso'),
    (re.compile(r'\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b'), 'dmy_num'),  # Indian convention: day first
    (re.compile(rf'\b{_MON}\.?\s+(\d{{4}})\b', re.I), 'my'),
)
_VERSION = re.compile(r'\b(?:version|ver\.?|rev(?:ision)?\.?|v)\s*(\d+(?:\.\d+){0,3})\b', re.I)
_REF = re.compile(r'\b([A-Z]{1,6}(?:-[A-Z0-9]{1,8}){1,3})\b')
_STATUS = ((re.compile(r'\b(superseded|replaced by|withdrawn|obsolete|archived)\b', re.I), 'superseded'),
           (re.compile(r'\bdraft\b', re.I), 'draft'))
_KEYS = {
    'title': ('document', 'title', 'subject', 'name'),
    'version': ('version', 'rev', 'revision', 'edition'),
    'ref': ('reference', 'ref', 'document id', 'doc id', 'document no', 'doc no'),
    'effective': ('effective', 'effective from', 'effective date', 'in force from'),
    'doc_date': ('date', 'dated', 'issued', 'issue date', 'updated', 'last updated', 'published', 'approved on',
                 'last reviewed', 'reviewed'),
    'valid_until': ('valid until', 'valid till', 'expires', 'expiry', 'review date'),
    'owner': ('owner', 'document owner', 'process owner', 'issued by', 'approved by', 'author', 'prepared by', 'from'),
    'status_hint': ('status',),
    'supersedes': ('replaces', 'supersedes'),
    'scope': ('applies to', 'scope', 'audience', 'client', 'department'),
}
_KEY_OF = {k: name for name, keys in _KEYS.items() for k in keys}
_KV_LINE = re.compile(r'^\s*([A-Za-z][A-Za-z ]{1,28}?)\s*[:|]\s*(\S.{0,160}?)\s*$')
_TYPES = (
    (re.compile(r'\b(sop|standard operating procedure|procedure)\b', re.I), 'sop'),
    (re.compile(r'\bpolicy\b', re.I), 'policy'),
    (re.compile(r'\b(memo|memorandum|circular|notice)\b', re.I), 'memo'),
    (re.compile(r'\b(faq|frequently asked)\b', re.I), 'faq'),
    (re.compile(r'\b(work instruction|checklist|guideline)\b', re.I), 'work_instruction'),
    (re.compile(r'\b(training|onboarding|induction)\b', re.I), 'training'),
    (re.compile(r'\b(agreement|contract|sow|statement of work)\b', re.I), 'contract'),
)
_MEDIA_TYPES = {'message/rfc822': 'email', 'application/json': 'chat', 'text/vtt': 'transcript',
                'application/x-subrip': 'transcript'}


@dataclass(frozen=True)
class MetaField:
    value: str
    locator: str  # block locator, or 'origin' for the file name / URI
    confidence: float


def norm_key(key: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z ]+', ' ', key.lower())).strip()


def parse_date(text: str) -> date | None:
    """First complete date in the text (a month-only date counts as its first day)."""
    best = None
    for rx, kind in _DATES:
        for m in rx.finditer(text):
            try:
                if kind == 'dmy':
                    d = date(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1)))
                elif kind == 'mdy':
                    d = date(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2)))
                elif kind == 'iso':
                    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                elif kind == 'dmy_num':
                    d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
                else:
                    d = date(int(m.group(2)), _MONTHS[m.group(1).lower()], 1)
            except (ValueError, KeyError):
                continue
            if best is None or m.start() < best[0]:
                best = (m.start(), d)
    return best[1] if best else None


class _Meta:
    def __init__(self):
        self.fields: dict[str, MetaField] = {}

    def put(self, name, value, locator, confidence):
        value = (value or '').strip()[:300]
        if value and (name not in self.fields or confidence > self.fields[name].confidence):
            self.fields[name] = MetaField(value, locator, round(confidence, 3))

    def key_value(self, key, value, locator, base):
        name = _KEY_OF.get(norm_key(key))
        if name is None:
            return
        rank = _KEYS[name].index(norm_key(key)) * 0.01  # earlier keys are stronger
        if name in ('effective', 'doc_date', 'valid_until'):
            if d := parse_date(value):
                self.put(name, d.isoformat(), locator, base - rank)
        elif name == 'version':
            if m := (_VERSION.search(value) or re.search(r'(\d+(?:\.\d+){0,3})', value)):
                self.put(name, m.group(1), locator, base - rank)
        elif name == 'ref':
            if m := _REF.search(value):
                self.put(name, m.group(1), locator, base - rank)
        elif name == 'status_hint':
            for rx, status in _STATUS:
                if rx.search(value):
                    self.put(name, status, locator, base - rank)
                    break
            else:
                if re.search(r'\b(current|active|approved|in force|final)\b', value, re.I):
                    self.put(name, 'current', locator, base - rank)
        else:
            self.put(name, value, locator, base - rank)


def _cells(block: Block) -> list[str]:
    try:
        data = json.loads(block.content)
    except ValueError:
        return []
    if isinstance(data, list):
        return [str(c).strip() for c in data if str(c).strip()]
    if isinstance(data, dict):  # spreadsheet row: {"A1": {"value": "Version"}, "B1": {...}}
        return [str(v.get('value', '')).strip() for _, v in sorted(data.items()) if isinstance(v, dict) and v.get('value')]
    return []


def _file_name(origin_uri: str) -> str:
    name = unquote(origin_uri.rstrip('/').rsplit('/', 1)[-1].rsplit(':', 1)[-1])
    return re.sub(r'\.[A-Za-z0-9]{1,5}$', '', name).replace('_', ' ').strip()


def _looks_like_title(text: str) -> bool:
    """A short line that is not a sentence: a rule such as "Leave is capped at 6 days." is content, not a name."""
    text = text.strip()
    return 0 < len(text) <= 120 and len(text.split()) <= 12 and '\n' not in text and text[-1] not in '.!?;:'


def infer(blocks: tuple[Block, ...], *, media_type: str, origin_uri: str) -> dict[str, MetaField]:
    meta = _Meta()
    top = blocks[:HEADER_BLOCKS]
    for b in top:
        if b.kind == 'table_row' and len(cells := _cells(b)) == 2:
            meta.key_value(cells[0], cells[1], b.locator, 0.95)
        elif b.locator.startswith('header:'):
            name, _, value = b.content.partition(': ')
            field = {'subject': 'title', 'date': 'doc_date', 'from': 'owner'}.get(norm_key(name))
            if field == 'doc_date':
                if d := parse_date(value):
                    meta.put(field, d.isoformat(), b.locator, 0.9)
            elif field:
                meta.put(field, value, b.locator, 0.85)
        elif b.kind in ('paragraph', 'list_item'):
            for line in b.content.splitlines():
                if m := _KV_LINE.match(line):
                    meta.key_value(m.group(1), m.group(2), b.locator, 0.9)
            if m := re.search(r'\b(?:effective|in force|applies)\s+(?:from|on|w\.?e\.?f\.?)?\s*:?\s*(.{0,40})', b.content, re.I):
                if d := parse_date(m.group(1)):
                    meta.put('effective', d.isoformat(), b.locator, 0.8)
    heading = next((b for b in top if b.kind == 'heading' and not b.locator.startswith('header:')), None)
    title_block = heading or next((b for b in top if b.kind == 'paragraph' and _looks_like_title(b.content)), None)
    if title_block is not None:
        meta.put('title', re.sub(r'^#{1,6}\s+', '', title_block.content), title_block.locator, 0.8 if heading else 0.6)
    title = meta.fields.get('title')
    for text, locator, confidence in ((title.value, title.locator, 0.85) if title else ('', '', 0),
                                      (_file_name(origin_uri), 'origin', 0.6)):
        if not text:
            continue
        if m := _VERSION.search(text):
            meta.put('version', m.group(1), locator, confidence)
        if m := _REF.search(text):
            meta.put('ref', m.group(1), locator, confidence - 0.05)
        for rx, status in _STATUS:
            if rx.search(text):
                meta.put('status_hint', status, locator, confidence - 0.1)
                break
    if not meta.fields.get('title') and (name := _file_name(origin_uri)):
        meta.put('title', name, 'origin', 0.5)
    if doc_type := _MEDIA_TYPES.get(media_type):
        meta.put('doc_type', doc_type, 'origin', 0.95)
    elif title := meta.fields.get('title'):
        for rx, doc_type in _TYPES:
            if rx.search(title.value):
                meta.put('doc_type', doc_type, title.locator, 0.75)
                break
    return meta.fields
