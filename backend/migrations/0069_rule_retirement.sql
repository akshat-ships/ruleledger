-- Retiring a rule (M18). A candidate of kind 'retirement' ends one current version from a date: on publication the
-- version is retracted and re-recorded with valid_to set to that date, under the retirement's own publication (so
-- the change feed, acknowledgements and lead time treat it like any other change). Nothing is deleted, and a
-- retirement passes the same review and approval chain as any change. Published versions keep their own kinds.
ALTER TABLE candidates DROP CONSTRAINT candidates_kind_check;
ALTER TABLE candidates ADD CONSTRAINT candidates_kind_check
    CHECK (kind IN ('rule','procedure','definition','practice','retirement'));
ALTER TABLE candidates ADD CONSTRAINT candidates_retirement_shape
    CHECK (kind <> 'retirement' OR (replaces_version_id IS NOT NULL AND valid_to IS NULL));
