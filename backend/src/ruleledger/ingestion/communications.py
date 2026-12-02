"""Bounded parsers for communication formats: HTML, e-mail, meeting transcripts, chat exports.

Ported from the legacy MVP (`app/ingest/parsers/textual.py`, `connectors/teams.py`) onto
Ruleledger's canonical blocks. Standard library only; no script, style or remote content is
evaluated. Every block keeps an exact, quotable `content` and a stable locator that a
citation can point to (an element, an e-mail header or body paragraph, a transcript cue
with its start time, or a chat message id with its timestamp).

These formats are evidence of what people said, not approved rules: triage and owner
review decide whether anything in them becomes knowledge.
"""

from __future__ import annotations

import email
import json
import re
from email import policy
from html.parser import HTMLParser

from ruleledger.ingestion.blocks import ParseReviewRequired

HTML = 'text/html'
EML = 'message/rfc822'
VTT = 'text/vtt'
SRT = 'application/x-subrip'
CHAT_JSON = 'application/json'
MEDIA_TYPES = frozenset({HTML, EML, VTT, SRT, CHAT_JSON})
MAX_MESSAGES = 5000


def _decode(payload: bytes) -> str:
    try:
        text = payload.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise ParseReviewRequired('invalid_encoding') from exc
    if '\x00' in text:
        raise ParseReviewRequired('non_text_content')
    return text.replace('\r\n', '\n').replace('\r', '\n')


def _clean(text: str) -> str:
    return re.sub(r'\s+', ' ', text).strip()


def signature_ok(media_type: str, payload: bytes) -> bool:
    """Cheap content check before quarantine admits a text-based communication file."""
    try:
        head = payload[:4096].decode('utf-8-sig').lstrip()
    except UnicodeDecodeError:
        return False
    if media_type == HTML:
        return head[:1] == '<'
    if media_type == VTT:
        return head.startswith('WEBVTT')
    if media_type == SRT:
        return bool(re.match(r'\d+\s*\n\s*\d{1,2}:\d{2}:\d{2}[,.]\d{3}\s*-->', head))
    if media_type == CHAT_JSON:
        return head[:1] in ('{', '[')
    if media_type == EML:
        return bool(re.match(r'[A-Za-z][A-Za-z0-9-]*:[ \t]', head)) and ('\n\n' in head or '\r\n\r\n' in head)
    return False


# ------------------------------------------------------------------------------- html

_SKIP = frozenset({'script', 'style', 'nav', 'header', 'footer', 'aside', 'noscript', 'form', 'template',
                   'svg', 'iframe', 'object', 'head'})
_TEXT = {'h1': 'heading', 'h2': 'heading', 'h3': 'heading', 'h4': 'heading', 'h5': 'heading', 'h6': 'heading',
         'p': 'paragraph', 'li': 'list_item', 'blockquote': 'paragraph', 'pre': 'paragraph',
         'dt': 'paragraph', 'dd': 'paragraph', 'caption': 'paragraph'}
_VOID = frozenset({'br', 'hr', 'img', 'input', 'meta', 'link', 'area', 'base', 'col', 'embed', 'source', 'wbr'})


class _Html(HTMLParser):
    def __init__(self, out):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.stack = out, 0, []
        self.text, self.kind, self.level = [], None, None
        self.element = self.table = self.row_no = 0
        self.row, self.cell = None, None

    def handle_starttag(self, tag, attrs):
        if tag in _VOID:
            if tag == 'br' and self.kind:
                self.text.append(' ')
            return
        self.stack.append(tag)
        if self.skip or tag in _SKIP or dict(attrs).get('role') in ('navigation', 'banner', 'contentinfo'):
            self.skip += 1
            return
        if tag == 'table':
            self._flush()
            self.table += 1
            self.row_no = 0
        elif tag == 'tr' and self.table:
            self.row_no += 1
            self.row = []
        elif tag in ('td', 'th') and self.row is not None:
            self.cell = []
        elif tag in _TEXT and self.row is None and self.kind is None:
            self.kind, self.text = _TEXT[tag], []
            self.level = int(tag[1]) if self.kind == 'heading' else None

    def handle_endtag(self, tag):
        if tag in _VOID or tag not in self.stack:
            return
        while self.stack:  # tolerate unclosed inner tags
            open_tag = self.stack.pop()
            if self.skip:
                self.skip -= 1
                if open_tag == tag:
                    return
                continue
            self._close(open_tag)
            if open_tag == tag:
                return

    def _close(self, tag):
        if tag in ('td', 'th') and self.cell is not None and self.row is not None:
            self.row.append(_clean(''.join(self.cell)))
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self.out.row(f'table:{self.table}:row:{self.row_no}', self.row)
            self.row = None
        elif tag in _TEXT and self.kind and self.row is None:
            self._flush()

    def handle_data(self, data):
        if self.skip:
            return
        if self.cell is not None:
            self.cell.append(data)
        elif self.kind:
            self.text.append(data)
        elif _clean(data) and self.row is None:  # bare text outside any block element
            self.element += 1
            self.out.add('paragraph', f'element:{self.element}', _clean(data))

    def _flush(self):
        if self.kind:
            text = _clean(''.join(self.text))
            if text:
                self.element += 1
                self.out.add(self.kind, f'element:{self.element}', text, self.level)
        self.kind, self.text = None, []


def parse_html(payload: bytes, out) -> None:
    parser = _Html(out)
    parser.feed(_decode(payload))
    parser.close()
    parser._flush()


# ------------------------------------------------------------------------------ e-mail

_QUOTE_HEADER = re.compile(
    r'^(On .{5,200}wrote:|-{2,}\s*(?:Original|Forwarded) Message\s*-{2,}|From: .+\n(?:Sent|Date): |_{10,})',
    re.M | re.I)
_SIGNOFF = re.compile(r'^(--\s*$|(?:best |kind |warm )?regards,?$|thanks,?$|thank you,?$|cheers,?$|sent from my )', re.I)
_HEADERS = ('from', 'to', 'cc', 'date', 'subject', 'message-id', 'in-reply-to', 'auto-submitted', 'authentication-results')


def strip_reply_and_signature(body: str) -> str:
    """Keep only what this message adds: drop quoted earlier messages and the signature."""
    m = _QUOTE_HEADER.search(body)
    if m:
        body = body[:m.start()]
    lines = [ln for ln in body.split('\n') if not ln.lstrip().startswith('>')]
    for i in range(len(lines) - 1, -1, -1):
        if _SIGNOFF.match(lines[i].strip()) and len(lines) - i <= 8:
            lines = lines[:i]
            break
    return '\n'.join(lines).strip()


def _html_text(markup: str) -> str:
    lines = []

    class Collector:
        def add(self, kind, locator, content, level=None):
            lines.append(content)

        def row(self, locator, cells):
            lines.append(' | '.join(c for c in cells if c))

    parse_html(markup.encode(), Collector())
    return '\n\n'.join(lines)


def parse_eml(payload: bytes, out) -> None:
    msg = email.message_from_bytes(payload, policy=policy.default)
    for name in _HEADERS:
        value = msg.get(name)
        if value:
            out.add('heading' if name == 'subject' else 'header', f'header:{name}',
                    f'{name.title()}: {_clean(str(value))[:500]}')
    part = msg.get_body(preferencelist=('plain', 'html'))
    body = ''
    if part is not None:
        body = part.get_content()
        if part.get_content_type() == 'text/html':
            body = _html_text(body)
    paragraph = 0
    for chunk in re.split(r'\n\s*\n', strip_reply_and_signature(body.replace('\r\n', '\n'))):
        if _clean(chunk):
            paragraph += 1
            out.add('paragraph', f'body:paragraph:{paragraph}', _clean(chunk))
    for n, attachment in enumerate(msg.iter_attachments(), 1):
        name = attachment.get_filename()
        if name:  # recorded, not parsed: attachments enter as their own source revisions
            out.add('header', f'attachment:{n}', f'Attachment: {_clean(name)[:200]}')


# ------------------------------------------------------------------ meeting transcripts

_CUE = re.compile(r'(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,]\d{3}\s*-->')


def parse_cues(payload: bytes, out) -> None:
    """WebVTT or SRT: one turn per speaker run, located by cue number and start time."""
    turns: list[list] = []
    number = 0  # counts cues only, not the WEBVTT header, NOTE or STYLE blocks
    for cue in re.split(r'\n\s*\n', _decode(payload)):
        lines = [ln for ln in cue.strip().split('\n') if ln.strip()]
        idx = next((i for i, ln in enumerate(lines) if '-->' in ln), None)
        if idx is None or not (m := _CUE.search(lines[idx])):
            continue
        number += 1
        start = f'{int(m.group(1) or 0):02d}:{m.group(2)}:{m.group(3)}'
        body, speaker = _clean(' '.join(lines[idx + 1:])), None
        if sv := re.match(r'^<v(?:\.[\w.-]+)?\s+([^>]+)>(.*)$', body):
            speaker, body = sv.group(1).strip(), sv.group(2)
        elif sp := re.match(r"^([A-Z][\w .'\-]{0,40}):\s+(.*)$", body):
            speaker, body = sp.group(1).strip(), sp.group(2)
        body = _clean(re.sub(r'<[^>]+>', '', body))
        if not body:
            continue
        if turns and speaker and turns[-1][2] == speaker:
            turns[-1][3] += ' ' + body
        else:
            turns.append([number, start, speaker, body])
    for number, start, speaker, body in turns:
        out.add('turn', f'cue:{number}@{start}', f'{speaker}: {body}' if speaker else body)


# ------------------------------------------------------------------------ chat exports

_SKIP_TYPES = frozenset({'systemEventMessage', 'unknownFutureValue', 'chatEvent', 'typing'})


def _author(sender) -> str | None:
    if isinstance(sender, dict):
        user = sender.get('user') if isinstance(sender.get('user'), dict) else {}
        name = user.get('displayName') or sender.get('displayName') or sender.get('name')
        return _clean(str(name)) if name else None
    return _clean(str(sender)) if sender else None


def _body(body) -> str:
    content = body.get('content', '') if isinstance(body, dict) else body
    content = str(content or '')
    if re.search(r'<[a-zA-Z/][^>]*>', content):
        return _clean(_html_text(content).replace('\n', ' '))
    return _clean(content)


def parse_chat_json(payload: bytes, out) -> None:
    """Microsoft Graph chatMessage exports (`value`/`messages` list or a bare list)."""
    try:
        data = json.loads(_decode(payload))
    except ValueError as exc:
        raise ParseReviewRequired('invalid_json') from exc
    items = data.get('value', data.get('messages')) if isinstance(data, dict) else data
    if not isinstance(items, list) or not items or not all(isinstance(m, dict) for m in items):
        raise ParseReviewRequired('unsupported_json_shape')  # only chat exports are accepted
    if len(items) > MAX_MESSAGES:
        raise ParseReviewRequired('message_limit')
    for n, m in enumerate(items, 1):
        if m.get('messageType') in _SKIP_TYPES or m.get('deletedDateTime'):
            continue
        text = _body(m.get('body', m.get('text', m.get('content', ''))))
        if not text:
            continue
        author = _author(m.get('from') or m.get('sender') or m.get('author'))
        message_id = _clean(str(m.get('id') or n))[:100]
        when = m.get('createdDateTime') or m.get('timestamp')
        locator = f'message:{message_id}' + (f'@{_clean(str(when))[:40]}' if when else '')
        if m.get('replyToId'):
            locator += f':reply-to:{_clean(str(m["replyToId"]))[:100]}'
        out.add('turn', locator, f'{author}: {text}' if author else text)


PARSERS = {HTML: parse_html, EML: parse_eml, VTT: parse_cues, SRT: parse_cues, CHAT_JSON: parse_chat_json}
