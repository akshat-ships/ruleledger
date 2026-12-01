-- Section structure of canonical blocks: heading level and enclosing headings (outermost first).
-- Derived at parse time from the format and numbering; used for citations and extraction context.
ALTER TABLE canonical_blocks ADD COLUMN heading_level smallint CHECK (heading_level BETWEEN 1 AND 6);
ALTER TABLE canonical_blocks ADD COLUMN section_path text[] NOT NULL DEFAULT '{}'
    CHECK (cardinality(section_path) <= 6);
