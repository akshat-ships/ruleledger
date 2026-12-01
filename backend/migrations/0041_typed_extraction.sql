-- Model-proposed typed value, scope hint and parameter name per extraction proposal (advisory until an
-- owner stages a candidate), and a count of items dropped per run for extraction quality reporting.
ALTER TABLE extraction_proposals ADD COLUMN typed_value jsonb
    CHECK (typed_value IS NULL OR jsonb_typeof(typed_value) = 'object');
ALTER TABLE extraction_proposals ADD COLUMN scope_hint jsonb NOT NULL DEFAULT '{}'
    CHECK (jsonb_typeof(scope_hint) = 'object');
ALTER TABLE extraction_proposals ADD COLUMN parameter text CHECK (parameter IS NULL OR length(parameter) BETWEEN 1 AND 120);
ALTER TABLE extraction_runs ADD COLUMN rejected_items integer NOT NULL DEFAULT 0 CHECK (rejected_items BETWEEN 0 AND 20);
