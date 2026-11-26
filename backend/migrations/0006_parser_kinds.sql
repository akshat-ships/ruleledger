ALTER TABLE canonical_blocks DROP CONSTRAINT canonical_blocks_kind_check;
ALTER TABLE canonical_blocks ADD CONSTRAINT canonical_blocks_kind_check
    CHECK (kind IN ('heading','paragraph','list_item','table_row'));
