# ADR-067 — Layout-aware PDF text layer

The PDF parser stored each page as one paragraph (`page:N`), so a rule in a PDF SOP had no section, a table was a run of text, and headers, footers and watermarks were mixed into the evidence. This ports the legacy MVP's tier-1 PDF rules (`app/ingest/parsers/pdf.py`) onto permissively licensed libraries, following ADR-007 (no AGPL PyMuPDF):

- **Character positions** come from pdfminer.six (MIT). pypdf's text visitor reports only chunk start positions and ignores kerning and word/character spacing; on a LibreOffice SOP it produced "Friday ." and moved ₹ to the end of clauses. pypdf remains the strict preflight (structure, encryption, page count).
- **Lines** group characters by baseline, so a symbol drawn in a fallback font (₹) stays inside its sentence; spaces are inserted only at visible gaps.
- **Layout rules** (`ingestion/pdf_layout.py`, pure and tested without PDF libraries): body size by character count; up to four larger sizes are heading levels, then short bold lines; bullets become list items; two-column pages read left then right only when both sides look like prose; text repeated at page edges on most pages (digits folded) is dropped; rotated text is skipped.
- **Wrapping**: a line continues the previous one only if the next line's first word would not have fitted, so short lines end paragraphs and list items.
- **Tables**: cells come from wide gaps or "a | b" text; consecutive row-like lines are grouped only after the run ends (a wrapped row is complete only after its last line), rows must align by count and column position, tables continue across pages, and a lone row falls back to a paragraph with every source line kept.
- **Locators** are `page:P:line:N` and `page:P:table:T:row:R` (reading order, counted before furniture removal). Earlier revisions keep their `page:N` locators; nothing is re-parsed.

Verified on the MVP corpus's SOP rendered two ways (synthetic variant and LibreOffice): every word of the text layer is present apart from page furniture, numbered headings give § citations, and the TDS table keeps its wrapped 194Q row. A 98-page document parses in about 4 s. A scanned PDF still raises `pdf_page_requires_ocr`.

Not included: OCR or vision for scanned pages, ruled-line table detection, merged cells, letter-spaced titles (kept as spaced letters), right-to-left scripts, and a layout benchmark across third-party PDFs.
