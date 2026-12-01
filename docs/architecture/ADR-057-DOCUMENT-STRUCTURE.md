# ADR-057 — Section structure of canonical blocks

Ports the heading-label and heading-promotion parts of the legacy MVP's structure inference (`app/ingest/segment.py`) as `ingestion/structure.py`. Ruleledger keeps evidence at block level, so the MVP's passage segmentation and document packs are not ported; each block instead carries its heading level and section path (enclosing headings, outermost first).

Evidence, in order: explicit headings from the format (Word heading styles, Markdown `#`, HTML h1–h6, slide title placeholders), then numbering for documents without explicit headings ("5.2 Price tolerance", "Part C - Exceptions"). Numbered lines that are values ("2 days", "1.5%") are never headings, and numbered lines that are most of a document are a step list, not an outline. E-mail headers never become sections. Spreadsheet rows get their sheet name. There is no model repair step: a document whose structure cannot be read stays flat.

Migration 0039 adds `heading_level` and `section_path` to `canonical_blocks`. Extraction receives the section of every block as context (prompt `proposal-v3`) but must still quote only the block content. `citation_label` renders "§5.2 Price tolerance" for answer cards.

Not included: PDFs stay one block per page until a layout-aware PDF tier exists (splitting by line would break quotes spanning line breaks); visual heading signals (bold, font size) are not captured by the current parsers.
