-- Immutable operator attestation; not a Microsoft credential or a scheduler grant.
CREATE TABLE connector_admin_reviews (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    request_id text NOT NULL,
    reviewed_by text NOT NULL,
    approved boolean NOT NULL,
    reviewed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id,workspace_id,request_id),
    FOREIGN KEY (organization_id,workspace_id,request_id) REFERENCES connector_onboarding_requests(organization_id,workspace_id,id),
    FOREIGN KEY (organization_id,reviewed_by) REFERENCES principals(organization_id,id)
);
ALTER TABLE connector_admin_reviews ENABLE ROW LEVEL SECURITY;
CREATE POLICY connector_admin_review_read ON connector_admin_reviews FOR SELECT USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY connector_admin_review_insert ON connector_admin_reviews FOR INSERT WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
