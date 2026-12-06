# ADR-095: Reading scanned PDFs and page photos (OCR)

Status: accepted (M15, 2026-12-05)

## Context

Rule documents often arrive as scans (signed client letters, stamped circulars, old SOPs) or phone photos of a
page. Until now a PDF page without a text layer stopped the whole document (`pdf_page_requires_ocr`) and images
could not be uploaded, so those rules never reached the knowledge base. The upload limit (1 MiB) also refused most
real scans.

## Decision

- **Local OCR on the worker** with Tesseract (English and Hindi traineddata) and Poppler's `pdftoppm`. No cloud
  service: page images never leave the worker. Installed in both images and the CI parser job. On by default when
  Tesseract is installed; `RULELEDGER_OCR=off` turns it off, `RULELEDGER_OCR_LANGUAGES` picks languages. Without an
  engine, scans go to human review as before.
- **Same structure rules as text PDFs.** Recognised lines (hOCR) become the positioned text runs that
  `pdf_layout.layout` already turns into headings, lists, tables, sections and citations. Only PDF pages *without*
  a text layer are rasterised (200 dpi, one page at a time); mixed documents keep their real text.
  - Font size comes from Tesseract's per-line estimate capped by the line's ink box (the estimate overshoots by up
    to 40%); body jitter within 35% of the median is flattened and larger sizes are clustered within 20%, so two
    headings of the same level stay at the same level. Measured: same structure across JPEG quality 40–95 on the
    synthetic page.
  - Table cells are split at gaps wider than two body sizes; baselines line up cells Tesseract reads separately.
- **Confidence travels with the text.** Each OCR'd block stores its weakest recognised word's confidence
  (`canonical_blocks.ocr_confidence`, migration 0066). Page confidence alone hides the dangerous case: on a blurred
  test scan, "1,00,000" was read as "4,00,000" at 22% while the page averaged 76%. Owners (proposals), reviewers
  (evidence) and client approvers (shared evidence) see "Read from a scan · N% sure"; below 80% it is an alert to
  check every number and name against the original. Nothing is dropped or auto-corrected.
- **Refusals go to review, not into the knowledge base half-read:** a page with ink but no words, or mean word
  confidence below 45 (`ocr_unreadable`); undecodable, multi-frame, tiny or over-40-megapixel images; OCR timeouts.
  Blank pages are skipped.
- **Uploads:** PNG, JPEG and TIFF through the same quarantine (signature check, malware screening, second-person
  review, release). Binary evidence up to 16 MiB (was 1 MiB; text uploads stay at 64 KiB); quarantine quotas
  raised to 256 MiB per workspace and 1 GiB per organisation of pending uploads.
- **Hostile input:** Pillow decodes with a pixel ceiling and re-encodes to greyscale PNG before Tesseract sees it;
  `pdftoppm` gets a private temp file; every subprocess has a timeout, an argument list, no shell and a minimal
  environment. Bandit findings for the subprocess calls are reviewed in `bandit-accepted.json`.

## Consequences

- Rules from scans can be proposed, reviewed, published and cited like any other source, with a visible reminder
  that the text was machine-read.
- Not measured on real documents yet: accuracy is tested on synthetic pages (clean, blurred, rotated 1.5°, noise).
  Before claiming numbers, run a held-out set of real scans from the pilot team.
- Known limits: no automatic deskew beyond what Tesseract tolerates, no page-orientation detection (EXIF rotation
  is applied; a photo taken sideways without EXIF will read poorly and be refused), bold is not detected on scans,
  handwriting is not supported, Hindi accuracy unmeasured. Large scans are memory-heavy on the base64 upload path;
  the streaming upload route should become the web default.
- ClamAV `StreamMaxLength` must be at least 16 MiB (its default, 25 MiB, is).
