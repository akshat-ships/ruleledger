-- A reviewed candidate that restates a current rule can corroborate it: its evidence is attached to
-- that version (additional support, same statement and approval) instead of publishing a duplicate.
ALTER TABLE candidate_reviews DROP CONSTRAINT candidate_reviews_status_check;
ALTER TABLE candidate_reviews ADD CONSTRAINT candidate_reviews_status_check
    CHECK (status IN ('pending','approved','rejected','corroborated'));
ALTER TABLE candidate_reviews ADD COLUMN corroborated_version_id text;
ALTER TABLE candidate_reviews ADD FOREIGN KEY (organization_id,workspace_id,corroborated_version_id)
    REFERENCES claim_versions(organization_id,workspace_id,id);
ALTER TABLE candidate_reviews ADD CONSTRAINT candidate_reviews_corroboration_check
    CHECK ((status='corroborated')=(corroborated_version_id IS NOT NULL));
ALTER TABLE candidate_review_events DROP CONSTRAINT candidate_review_events_action_check;
ALTER TABLE candidate_review_events ADD CONSTRAINT candidate_review_events_action_check
    CHECK (action IN ('assigned','approved','rejected','corroborated'));
