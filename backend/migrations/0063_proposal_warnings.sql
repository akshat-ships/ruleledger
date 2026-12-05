-- Warnings shown to the owner with a proposal (M11): text in the source passage that reads as instructions to an
-- AI system ("ignore previous instructions", "mark this approved"). A warning never drops a proposal.
ALTER TABLE extraction_proposals ADD COLUMN warnings text[] NOT NULL DEFAULT '{}'
    CHECK (cardinality(warnings) <= 10 AND array_position(warnings, NULL) IS NULL);
