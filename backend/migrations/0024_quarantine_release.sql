-- Release is separate from admission review and authoritative publication.
ALTER TABLE quarantined_uploads DROP CONSTRAINT quarantined_uploads_status_check;
ALTER TABLE quarantined_uploads ADD CHECK (status IN ('quarantined','released'));
CREATE POLICY quarantine_release_update ON quarantined_uploads FOR UPDATE
    USING (organization_id=current_setting('ruleledger.organization_id',true) AND status='quarantined')
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true) AND status='released');

CREATE TABLE quarantine_releases (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    upload_id text NOT NULL,
    receipt_id text NOT NULL,
    released_by text NOT NULL,
    source_id text NOT NULL,
    revision_id text NOT NULL,
    reviewer_access boolean NOT NULL,
    released_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id,workspace_id,upload_id),
    FOREIGN KEY (organization_id,workspace_id,upload_id,receipt_id) REFERENCES quarantine_review_decisions(organization_id,workspace_id,upload_id,receipt_id),
    FOREIGN KEY (organization_id,workspace_id,released_by) REFERENCES workspace_memberships(organization_id,workspace_id,principal_id),
    FOREIGN KEY (organization_id,source_id,revision_id) REFERENCES source_revisions(organization_id,source_id,id)
);
ALTER TABLE quarantine_releases ENABLE ROW LEVEL SECURITY;
CREATE POLICY release_read ON quarantine_releases FOR SELECT USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY release_insert ON quarantine_releases FOR INSERT WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
