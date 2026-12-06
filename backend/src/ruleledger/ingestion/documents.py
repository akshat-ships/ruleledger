"""Bounded native document parsing for synthetic fixtures, never executes macros.

The legacy parser design informs the canonical format. Production isolation,
malware checks and complete layout/quality evaluation remain prerequisites.
"""

import csv
import io
import json
from zipfile import ZipFile, BadZipFile

from ruleledger.ingestion.blocks import Block, MAX_BLOCKS, MAX_PAYLOAD, ParseReviewRequired, parse_text
from ruleledger.ingestion.communications import PARSERS as COMMUNICATION_PARSERS
from ruleledger.ingestion.structure import annotate

DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
PPTX = 'application/vnd.openxmlformats-officedocument.presentationml.presentation'
MAX_EXPANDED = 16 * 1024 * 1024
MAX_CELLS = 50_000
MAX_PAGES = 100


def _office_preflight(payload):
    try:
        with ZipFile(io.BytesIO(payload)) as archive:
            entries = archive.infolist()
            if (len(entries) > 1000 or sum(i.file_size for i in entries) > MAX_EXPANDED
                    or any(i.flag_bits & 1 or i.filename.lower().endswith('vbaproject.bin') for i in entries)):
                raise ParseReviewRequired('office_package_limit')
    except BadZipFile as exc:
        raise ParseReviewRequired('invalid_office_package') from exc


class _Collector:
    def __init__(self, ocr=None):
        self.blocks = []
        self.characters = 0
        self.ocr = ocr  # local OCR engine (ingestion.ocr.TesseractOcr) or None: scans go to review
        self.page_words: dict[int, dict[str, int]] = {}  # page number -> OCR word -> lowest confidence, for pages read from a scan

    def add(self, kind, locator, content, level=None):
        if not content.strip():
            return
        self.characters += len(content)
        if len(self.blocks) >= MAX_BLOCKS or self.characters > MAX_EXPANDED:
            raise ParseReviewRequired('extracted_content_limit')
        if '\x00' in content:
            raise ParseReviewRequired('invalid_extracted_text')
        confidence = None
        if self.page_words and locator.startswith('page:'):
            words = self.page_words.get(int(locator.split(':')[1]))
            if words is not None:  # rated by its weakest recognised word
                confidence = min((c for w, c in words.items() if w in content), default=min(words.values(), default=0))
        self.blocks.append(Block(len(self.blocks),kind,locator,content,level,ocr_confidence=confidence))

    def row(self, locator, cells):
        if any(c != '' for c in cells):
            self.add('table_row', locator, json.dumps(cells,ensure_ascii=False))


def _docx(payload, out):
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    doc = Document(io.BytesIO(payload))
    paragraph_no = table_no = 0
    for item in doc.iter_inner_content():
        if isinstance(item, Paragraph):
            paragraph_no += 1
            style = item.style.name if item.style else ''
            kind = 'heading' if style.startswith('Heading') else 'list_item' if style.startswith('List') else 'paragraph'
            level = int(style.split()[-1]) if kind == 'heading' and style.split()[-1].isdigit() else None
            out.add(kind, f'paragraph:{paragraph_no}', item.text, level)
        elif isinstance(item, Table):
            table_no += 1
            for row_no, row in enumerate(item.rows, 1):
                out.row(f'table:{table_no}:row:{row_no}', [c.text for c in row.cells])


def _xlsx(payload, out):
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(payload), read_only=True, data_only=False, keep_links=False)
    count = 0
    try:
        for sheet in book.worksheets:
            if sheet.max_row is None or sheet.max_column is None or sheet.max_row * sheet.max_column > MAX_CELLS:
                raise ParseReviewRequired('spreadsheet_dimensions')
            for row_no, row in enumerate(sheet.iter_rows(),1):
                count += len(row)
                if count > MAX_CELLS:
                    raise ParseReviewRequired('spreadsheet_cell_limit')
                cells = {}
                for cell in row:
                    if cell.value is not None:
                        cells[cell.coordinate] = {'formula':str(cell.value)} if cell.data_type == 'f' else {'value':str(cell.value)}
                if cells:
                    out.add('table_row',f'sheet:{sheet.title}:row:{row_no}',json.dumps(cells,ensure_ascii=False))
    finally:
        book.close()


def _pptx(payload, out):
    from pptx import Presentation
    deck = Presentation(io.BytesIO(payload))
    if len(deck.slides) > MAX_PAGES:
        raise ParseReviewRequired('slide_limit')
    for slide_no, slide in enumerate(deck.slides,1):
        for shape_no, shape in enumerate(slide.shapes,1):
            locator = f'slide:{slide_no}:shape:{shape_no}'
            if shape.has_table:
                for row_no,row in enumerate(shape.table.rows,1):
                    out.row(f'{locator}:row:{row_no}',[cell.text for cell in row.cells])
            elif shape.has_text_frame:
                title = shape.is_placeholder and 'TITLE' in str(shape.placeholder_format.type)
                for para_no, paragraph in enumerate(shape.text_frame.paragraphs,1):
                    out.add('heading' if title else 'paragraph',f'{locator}:paragraph:{para_no}',paragraph.text,1 if title else None)


_BOLD = ('bold', 'black', 'heavy', 'semibold', 'demi')


def _pdf_pages(payload):
    """Positioned text runs per page from pdfminer.six's character boxes.

    Characters are grouped by baseline (the same for every font on a line, so a currency sign
    drawn in a fallback font stays in place), ordered left to right, with a space inserted at a
    visible gap. A line is cut into runs where characters are more than one font size apart
    (table cells, tab stops). Rotated characters (watermarks, margin notes) are skipped.
    """
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTChar
    from ruleledger.ingestion.pdf_layout import Page, Run

    def chars(item):
        if isinstance(item, LTChar):
            yield item
        elif hasattr(item, '__iter__'):
            for child in item:
                yield from chars(child)

    pages = []
    for layout_page in extract_pages(io.BytesIO(payload), maxpages=MAX_PAGES, laparams=LAParams(detect_vertical=False)):
        left, bottom = layout_page.x0, layout_page.y0
        upright = [c for c in chars(layout_page)
                   if c.upright and abs(c.matrix[1]) <= 1e-3 and abs(c.matrix[2]) <= 1e-3 and c.get_text() != '']
        upright.sort(key=lambda c: (-c.matrix[5], c.x0))
        lines: list[list] = []
        for c in upright:
            if lines and abs(lines[-1][0].matrix[5] - c.matrix[5]) <= 0.3 * max(c.size, lines[-1][0].size):
                lines[-1].append(c)
            else:
                lines.append([c])
        runs = []
        for line in lines:
            line.sort(key=lambda c: c.x0)
            current = []
            for c in line:
                if current and c.x0 - current[-1].x1 > max(c.size, 1.0):
                    runs.append(_run(Run, current, bottom, left))
                    current = []
                current.append(c)
            runs.append(_run(Run, current, bottom, left))
        pages.append(Page(layout_page.width, layout_page.height, tuple(r for r in runs if r.text)))
    return pages


def _run(Run, chars, bottom, left):
    text, previous = '', None
    for c in chars:
        glyph = c.get_text()
        if previous is not None and not glyph.isspace() and not text.endswith(' ') and c.x0 - previous.x1 > 0.15 * c.size:
            text += ' '
        text += glyph
        previous = c
    inked = [c for c in chars if c.get_text().strip()] or chars
    bold = all(any(w in c.fontname.casefold() for w in _BOLD) for c in inked)
    return Run(chars[0].x0 - left, chars[-1].x1 - left, chars[0].matrix[5] - bottom,
               round(max(c.size for c in inked), 1), bold, ' '.join(text.split()))


def _pdf(payload, out):
    """Layout-aware text layer: headings, lists, tables, reading order; scanned pages need OCR."""
    from pypdf import PdfReader
    from ruleledger.ingestion.pdf_layout import layout
    doc = PdfReader(io.BytesIO(payload), strict=True)  # strict preflight: structure, encryption, size
    if doc.is_encrypted or len(doc.pages) > MAX_PAGES:
        raise ParseReviewRequired('pdf_encrypted_or_page_limit')
    pages = _pdf_pages(payload)
    if len(pages) != len(doc.pages):
        raise ParseReviewRequired('pdf_page_mismatch')
    for number, page in enumerate(pages, 1):
        if not page.runs:
            if out.ocr is None:
                raise ParseReviewRequired('pdf_page_requires_ocr')
            pages[number - 1] = _ocr_page(out, out.ocr.read_pdf_page(payload, number), number)
            continue
        text = ''.join(r.text for r in page.runs)
        if text.count('\ufffd') + 6 * text.count('(cid:') > 0.05 * len(text):
            raise ParseReviewRequired('pdf_text_unreadable')
    for kind, locator, content, level in layout(pages):
        out.add(kind, locator, content, level)


def _ocr_page(out, read, number):
    """A page read by OCR as layout input; its blocks carry their weakest word's confidence. Blank pages stay empty."""
    from ruleledger.ingestion.ocr import checked, to_page, word_confidences
    from ruleledger.ingestion.pdf_layout import Page
    if checked(read) is None:
        return Page(1.0, 1.0, ())
    out.page_words[number] = word_confidences(read)
    return to_page(read)


def _image(payload, out):
    """A scan or photo of a page (PNG, JPEG, TIFF): one page, read by OCR."""
    from ruleledger.ingestion.pdf_layout import layout
    if out.ocr is None:
        raise ParseReviewRequired('image_requires_ocr')
    page = _ocr_page(out, out.ocr.read_image(payload), 1)
    for kind, locator, content, level in layout([page]):
        out.add(kind, locator, content, level)


IMAGE_TYPES = ('image/png', 'image/jpeg', 'image/tiff')


def _csv(payload,out):
    count = 0
    for row_no,row in enumerate(csv.reader(io.StringIO(payload.decode('utf-8-sig')),strict=True),1):
        count += len(row)
        if count > MAX_CELLS:
            raise ParseReviewRequired('csv_cell_limit')
        out.row(f'row:{row_no}',row)


def parse_document(payload: bytes, media_type: str, *, ocr=None) -> tuple[Block,...]:
    """Canonical blocks. With an OCR engine, scanned PDF pages and page images are read; without one they need review."""
    if not 0 < len(payload) <= MAX_PAYLOAD:
        raise ParseReviewRequired('payload_size')
    if media_type in ('text/plain','text/markdown'):
        return annotate(parse_text(payload,media_type))
    parsers = {DOCX:_docx,XLSX:_xlsx,PPTX:_pptx,'application/pdf':_pdf,'text/csv':_csv,**dict.fromkeys(IMAGE_TYPES,_image),**COMMUNICATION_PARSERS}
    parser = parsers.get(media_type)
    if parser is None:
        raise ParseReviewRequired('unsupported_format')
    if media_type in (DOCX,XLSX,PPTX):
        _office_preflight(payload)
    out = _Collector(ocr)
    try:
        parser(payload,out)
    except (ParseReviewRequired, ImportError):
        raise
    except Exception as exc:
        raise ParseReviewRequired('document_parse_failed') from exc
    if not out.blocks:
        raise ParseReviewRequired('empty_document')
    return annotate(tuple(out.blocks))
