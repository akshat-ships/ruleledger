-- Independent review is pinned to one immutable screening result, not publication.
CREATE TABLE quarantine_reviews (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    upload_id text NOT NULL,
    receipt_id text NOT NULL,
    assigned_by text NOT NULL,
    reviewer_id text NOT NULL,
    assigned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id,workspace_id,upload_id,receipt_id),
    FOREIGN KEY (organization_id,workspace_id,upload_id,receipt_id) REFERENCES quarantine_scan_receipts(organization_id,workspace_id,upload_id,id),
    FOREIGN KEY (organization_id,workspace_id,assigned_by) REFERENCES workspace_memberships(organization_id,workspace_id,principal_id),
    FOREIGN KEY (organization_id,workspace_id,reviewer_id) REFERENCES workspace_memberships(organization_id,workspace_id,principal_id),
    CHECK (assigned_by<>reviewer_id)
);
CREATE TABLE quarantine_review_decisions (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    upload_id text NOT NULL,
    receipt_id text NOT NULL,
    approved boolean NOT NULL,
    rationale text NOT NULL CHECK (length(btrim(rationale)) BETWEEN 1 AND 2000),
    decided_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id,workspace_id,upload_id,receipt_id),
    FOREIGN KEY (organization_id,workspace_id,upload_id,receipt_id) REFERENCES quarantine_reviews(organization_id,workspace_id,upload_id,receipt_id)
);
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['quarantine_reviews','quarantine_review_decisions'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('CREATE POLICY review_read ON %I FOR SELECT USING (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
        EXECUTE format('CREATE POLICY review_insert ON %I FOR INSERT WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
    END LOOP;
END $$;
