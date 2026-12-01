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
    def __init__(self):
        self.blocks = []
        self.characters = 0

    def add(self, kind, locator, content, level=None):
        if not content.strip():
            return
        self.characters += len(content)
        if len(self.blocks) >= MAX_BLOCKS or self.characters > MAX_EXPANDED:
            raise ParseReviewRequired('extracted_content_limit')
        if '\x00' in content:
            raise ParseReviewRequired('invalid_extracted_text')
        self.blocks.append(Block(len(self.blocks),kind,locator,content,level))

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


def _pdf(payload, out):
    from pypdf import PdfReader
    doc = PdfReader(io.BytesIO(payload), strict=True)
    if doc.is_encrypted or len(doc.pages) > MAX_PAGES:
        raise ParseReviewRequired('pdf_encrypted_or_page_limit')
    for page_no,page in enumerate(doc.pages,1):
        text = page.extract_text() or ''
        if not text.strip():
            raise ParseReviewRequired('pdf_page_requires_ocr')
        out.add('paragraph',f'page:{page_no}',text)


def _csv(payload,out):
    count = 0
    for row_no,row in enumerate(csv.reader(io.StringIO(payload.decode('utf-8-sig')),strict=True),1):
        count += len(row)
        if count > MAX_CELLS:
            raise ParseReviewRequired('csv_cell_limit')
        out.row(f'row:{row_no}',row)


def parse_document(payload: bytes, media_type: str) -> tuple[Block,...]:
    if not 0 < len(payload) <= MAX_PAYLOAD:
        raise ParseReviewRequired('payload_size')
    if media_type in ('text/plain','text/markdown'):
        return annotate(parse_text(payload,media_type))
    parsers = {DOCX:_docx,XLSX:_xlsx,PPTX:_pptx,'application/pdf':_pdf,'text/csv':_csv,**COMMUNICATION_PARSERS}
    parser = parsers.get(media_type)
    if parser is None:
        raise ParseReviewRequired('unsupported_format')
    if media_type in (DOCX,XLSX,PPTX):
        _office_preflight(payload)
    out = _Collector()
    try:
        parser(payload,out)
    except (ParseReviewRequired, ImportError):
        raise
    except Exception as exc:
        raise ParseReviewRequired('document_parse_failed') from exc
    if not out.blocks:
        raise ParseReviewRequired('empty_document')
    return annotate(tuple(out.blocks))
