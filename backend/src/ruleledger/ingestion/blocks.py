"""Canonical text blocks, inspired by the legacy parser interface."""

from dataclasses import dataclass
import re


MAX_PAYLOAD = 16_777_216  # binary evidence (0066); text uploads stay at 64 KiB
MAX_BLOCKS = 20_000


class ParseReviewRequired(ValueError):
    """Unsupported or ambiguous content; no knowledge is published."""


@dataclass(frozen=True, slots=True)
class Block:
    ordinal: int
    kind: str
    locator: str
    content: str
    level: int | None = None  # heading level, 1 = top
    section: tuple[str, ...] = ()  # enclosing headings, outermost first
    ocr_confidence: int | None = None  # read from a scan or photo: the OCR engine's confidence for its page (0-100)


def parse_text(payload: bytes, media_type: str) -> tuple[Block, ...]:
    """Bounded UTF-8 plain text/Markdown; retain exact nonempty source lines."""
    if media_type not in ('text/plain', 'text/markdown'):
        raise ParseReviewRequired('unsupported_format')
    if not 0 < len(payload) <= MAX_PAYLOAD:
        raise ParseReviewRequired('payload_size')
    try:
        text = payload.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise ParseReviewRequired('invalid_encoding') from exc
    if any(ord(c) < 32 and c not in '\t\r\n' for c in text):
        raise ParseReviewRequired('non_text_content')
    blocks = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        kind = 'paragraph'
        if media_type == 'text/markdown':
            if re.match(r'^#{1,6}\s', line):
                kind = 'heading'
            elif re.match(r'^\s*(?:[-+*]|\d+\.)\s', line):
                kind = 'list_item'
        blocks.append(Block(len(blocks), kind, f'line:{line_number}', line))
        if len(blocks) > MAX_BLOCKS:
            raise ParseReviewRequired('too_many_blocks')
    if not blocks:
        raise ParseReviewRequired('empty_text')
    return tuple(blocks)
