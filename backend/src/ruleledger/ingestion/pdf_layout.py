"""Layout rules for PDF text runs: reading order, headings, lists, tables, headers and footers.

Ported from the legacy MVP's tier-1 PDF parser (`app/ingest/parsers/pdf.py`). That parser
used PyMuPDF, which is AGPL-licensed; this module works on plain text runs so the extraction
library can be the permissively licensed pypdf (see `documents._pdf`). Pure functions, no
PDF dependency, so the rules are tested without parser libraries.

Structure comes from layout only: font size relative to the body text, bold, short lines,
bullets, vertical gaps, column positions and text repeated at page edges. Content is kept
verbatim (no hyphen repair or rewording) because extraction quotes must match the source.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import json
import re

EDGE = 0.07  # top/bottom fraction of the page where headers and footers live
CELL_GAP = 3.0  # horizontal gap, in font sizes, that separates table cells
_BULLET = re.compile(r'^(?:[•▪◦‣\-–*]|\d{1,2}[.)]|\([a-z0-9]{1,3}\))\s+\S')
_PIPE = re.compile(r'\s+\|\s+')


def _join(text: str, more: str) -> str:
    """Join wrapped lines: no space after a word-attached hyphen ("e-" + "invoice"), else one space."""
    attached = len(text) >= 2 and text.endswith('-') and text[-2].isalnum()
    return text + ('' if attached else ' ') + more


@dataclass(frozen=True, slots=True)
class Run:
    """One positioned piece of text. y grows upwards (PDF user space); x0 < x1."""
    x0: float
    x1: float
    y: float
    size: float
    bold: bool
    text: str


@dataclass(slots=True)
class Line:
    page: int
    number: int  # reading order on the page, before header/footer removal
    runs: list[Run]
    col: int = 0

    @property
    def text(self) -> str:
        """Runs joined with a space only where there is a visible gap (kerned punctuation stays attached)."""
        out, prev = '', None
        for run in self.runs:
            piece = run.text.strip()
            if not piece:
                continue
            if prev is not None:
                out += ' ' if run.x0 - prev.x1 > 0.15 * run.size else ''
            out += piece
            prev = run
        return out

    @property
    def size(self) -> float:
        return round(max(r.size for r in self.runs), 1)

    @property
    def bold(self) -> bool:
        return all(r.bold for r in self.runs if r.text.strip())

    @property
    def x0(self) -> float:
        return min(r.x0 for r in self.runs)

    @property
    def x1(self) -> float:
        return max(r.x1 for r in self.runs)

    @property
    def y(self) -> float:
        return self.runs[0].y

    def cells(self) -> list[tuple[float | None, str]] | None:
        """Cells separated by wide gaps or written as 'a | b | c'; None for ordinary text."""
        piped = [c.strip() for c in _PIPE.split(self.text)]
        if len(piped) >= 2 and all(piped):
            return [(None, c) for c in piped]  # text-drawn row: no column positions
        groups: list[list[Run]] = []
        for run in self.runs:
            if not run.text.strip():
                continue
            if groups and run.x0 - groups[-1][-1].x1 < CELL_GAP * run.size:
                groups[-1].append(run)
            else:
                groups.append([run])
        if len(groups) < 2:
            return None
        return [(g[0].x0, ' '.join(r.text.strip() for r in g)) for g in groups]


@dataclass(frozen=True, slots=True)
class Page:
    width: float
    height: float
    runs: tuple[Run, ...]


def _lines(page_no: int, page: Page) -> list[Line]:
    runs = sorted((r for r in page.runs if r.text.strip()), key=lambda r: (-r.y, r.x0))
    rough: list[list[Run]] = []
    for run in runs:
        if rough and abs(rough[-1][0].y - run.y) <= 0.4 * max(run.size, rough[-1][0].size):
            rough[-1].append(run)
        else:
            rough.append([run])
    for group in rough:
        group.sort(key=lambda r: r.x0)
    lines = _columns(page_no, rough, page.width)
    lines.sort(key=lambda ln: (ln.col, -ln.y))
    for number, line in enumerate(lines, 1):
        line.number = number
    return lines


def _columns(page_no: int, rough: list[list[Run]], width: float) -> list[Line]:
    """Two-column pages read the left column before the right.

    A line is split where a gap crosses the middle of the page. The page is two-column only
    when both sides hold at least three lines and most lines on each side run close to that
    column's full width (prose), so a two-column table is not mistaken for columns.
    """
    mid = width / 2
    halves: list[tuple[list[Run], list[Run]] | None] = []
    for group in rough:
        left = [r for r in group if r.x1 <= mid + 5]
        right = [r for r in group if r.x0 >= mid - 5]
        halves.append((left, right) if len(left) + len(right) == len(group) else None)

    def prose(parts: list[list[Run]]) -> bool:
        if len(parts) < 3:
            return False
        starts, ends = [p[0].x0 for p in parts], [p[-1].x1 for p in parts]
        span = max(ends) - min(starts)
        return span > 0 and sum(e - min(starts) >= 0.8 * span for e in ends) >= 0.6 * len(parts)

    lefts = [h[0] for h in halves if h and h[0]]
    rights = [h[1] for h in halves if h and h[1]]
    crossing = sum(h is None for h in halves)
    if crossing <= 0.2 * len(rough) and prose(lefts) and prose(rights):
        out = []
        for group, half in zip(rough, halves):
            if half is None:
                out.append(Line(page_no, 0, group))  # full-width line (a title) stays first
                continue
            out += [Line(page_no, col, part) for col, part in enumerate(half) if part]
        for line in out:
            line.col = 1 if line.runs[0].x0 >= mid - 5 else 0
        return out
    return [Line(page_no, 0, group) for group in rough]


def _fold(text: str) -> str:
    return re.sub(r'\d+', '#', text.strip().casefold())


def _edges(pages: list[Page], lines: list[Line]) -> set[str]:
    """Text repeated at the top or bottom edge of most pages (page numbers folded)."""
    if len(pages) < 3:
        return set()
    seen = Counter()
    for page_no, page in enumerate(pages, 1):
        texts = {_fold(ln.text) for ln in lines if ln.page == page_no and _at_edge(ln, page)}
        seen.update(texts)
    return {t for t, n in seen.items() if n >= max(2, 0.6 * len(pages))}


def _at_edge(line: Line, page: Page) -> bool:
    return line.y > page.height * (1 - EDGE) or line.y < page.height * EDGE


def layout(pages: list[Page]) -> list[tuple[str, str, str, int | None]]:
    """(kind, locator, content, level) blocks in reading order."""
    lines = [ln for page_no, page in enumerate(pages, 1) for ln in _lines(page_no, page)]
    repeated = _edges(pages, lines)
    lines = [ln for ln in lines if not (_at_edge(ln, pages[ln.page - 1]) and _fold(ln.text) in repeated)]
    sizes = Counter()
    for ln in lines:
        sizes[ln.size] += len(ln.text)
    body = sizes.most_common(1)[0][0] if sizes else 10.0
    heading_sizes = sorted({ln.size for ln in lines if ln.size >= body * 1.15}, reverse=True)[:4]

    ends: dict[tuple[int, int], list[float]] = {}
    for ln in lines:
        ends.setdefault((ln.page, ln.col), []).append(ln.x1)
    # Right edge of each column: a high percentile, so one over-long line does not move it.
    right_edge = {key: sorted(xs)[int(0.9 * (len(xs) - 1))] for key, xs in ends.items()}

    def wrapped(line: Line, following: Line) -> bool:
        """The line runs on to the next: the next line's first word would not have fitted."""
        word = following.text.split()[0]
        glyph = (following.x1 - following.x0) / max(len(following.text), 1)
        return line.x1 + (len(word) + 1) * glyph > right_edge[(line.page, line.col)] - 2 * glyph

    out: list[tuple[str, str, str, int | None]] = []
    para: list[Line] = []
    kind = ['paragraph']
    # Consecutive row-like lines: [source lines, cells]. Grouped into tables only when the run ends,
    # because a wrapped row is complete (and comparable with its neighbours) only after its last line.
    table: list[list] = []
    tables_on_page: Counter = Counter()

    def flush_para() -> None:
        if para:
            text = para[0].text
            for ln in para[1:]:
                text = _join(text, ln.text)
            out.append((kind[0], f'page:{para[0].page}:line:{para[0].number}', text, None))
            para.clear()
        kind[0] = 'paragraph'

    def aligned(cells, previous, size) -> bool:
        if len(cells) != len(previous):
            return False
        return all(a is None and b is None or a is not None and b is not None and abs(a - b) <= 2 * size
                   for (a, _), (b, _) in zip(cells, previous))

    def flush_table() -> None:
        groups: list[list[list]] = []
        for row in table:
            if groups and aligned(row[1], groups[-1][-1][1], row[0][0].size):
                groups[-1].append(row)
            else:
                groups.append([row])
        for group in groups:
            if len(group) >= 2:
                page = group[0][0][0].page
                tables_on_page[page] += 1
                for row_no, (_, cells) in enumerate(group, 1):
                    out.append(('table_row', f'page:{page}:table:{tables_on_page[page]}:row:{row_no}',
                                json.dumps([c for _, c in cells], ensure_ascii=False), None))
            else:
                para.extend(group[0][0])  # a lone row is ordinary text; keep every source line
                flush_para()
        table.clear()

    def continue_cell(ln: Line) -> bool:
        """A wrapped cell: append to the matching column (text-drawn rows: re-split the row)."""
        lines_, cells = table[-1]
        last_line = lines_[-1]
        same_page = ln.page == last_line.page and ln.col == last_line.col
        if not same_page or last_line.y - ln.y > 1.7 * ln.size or ln.size != last_line.size:
            return False
        if cells[0][0] is None:
            if not wrapped(last_line, ln):
                return False
            raw = ' | '.join(c for _, c in cells) + ' ' + ln.text  # a wrap may carry a separator
            cells = [(None, c.strip()) for c in re.split(r'\s*\|\s+|\s+\|\s*', raw) if c.strip()]
        else:
            near = [i for i, (x, _) in enumerate(cells) if abs(ln.x0 - x) <= 2 * ln.size]
            if not near:
                return False
            x, text = cells[near[0]]
            cells = cells[:near[0]] + [(x, _join(text, ln.text))] + cells[near[0] + 1:]
        table[-1] = [lines_ + [ln], cells]
        return True

    prev: Line | None = None
    for ln in lines:
        gap = prev is None or ln.page != prev.page or ln.col != prev.col or prev.y - ln.y > 1.7 * ln.size
        cells = ln.cells()
        if cells and not (ln.size in heading_sizes):
            flush_para()
            table.append([[ln], cells])  # tables continue across pages while rows stay aligned
            prev = ln
            continue
        if table and continue_cell(ln):
            prev = ln
            continue
        if table:
            flush_table()
        is_heading = ln.size in heading_sizes and len(ln.text) < 120
        is_bold_head = (ln.bold and len(ln.text) < 90 and not ln.text.endswith(('.', ',', ';', ':'))
                        and (prev is None or not prev.bold or gap))
        if is_heading or is_bold_head:
            flush_para()
            level = heading_sizes.index(ln.size) + 1 if is_heading else len(heading_sizes) + 1
            out.append(('heading', f'page:{ln.page}:line:{ln.number}', ln.text, level))
        elif _BULLET.match(ln.text):
            flush_para()
            kind[0] = 'list_item'
            para.append(ln)
        else:
            # Lines run on from a wrapped line above them; a short line ends the paragraph or item.
            continues = para and not gap and ln.size == para[-1].size and (
                kind[0] == 'paragraph' or wrapped(para[-1], ln) and ln.x0 >= para[0].x0 - 1)
            if not continues:
                flush_para()
            para.append(ln)
        prev = ln
    flush_table()
    flush_para()
    return out
