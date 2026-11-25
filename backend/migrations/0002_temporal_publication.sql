ALTER TABLE candidates ADD COLUMN replaces_version_id text;
ALTER TABLE candidates ADD FOREIGN KEY (organization_id, workspace_id, replaces_version_id)
    REFERENCES claim_versions(organization_id, workspace_id, id);
ALTER TABLE publications ADD COLUMN review_digest text
    CHECK (review_digest IS NULL OR review_digest ~ '^[0-9a-f]{64}$');
ALTER TABLE claim_versions ADD COLUMN predecessor_version_id text;
ALTER TABLE claim_versions ADD FOREIGN KEY (organization_id, workspace_id, predecessor_version_id)
    REFERENCES claim_versions(organization_id, workspace_id, id);
