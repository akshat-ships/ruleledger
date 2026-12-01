-- A question nothing approved answers keeps status needs_review and records only who to ask
-- (role and reason, never rule content). Answered results now carry the answer card.
ALTER TABLE answer_jobs ADD COLUMN not_covered jsonb
    CHECK (not_covered IS NULL OR (jsonb_typeof(not_covered) = 'object' AND status = 'needs_review'));
