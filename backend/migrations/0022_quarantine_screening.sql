-- Append-only screening receipts; an upload remains quarantined even when clean.
CREATE TABLE quarantine_scan_receipts (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    upload_id text NOT NULL,
    id text NOT NULL,
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    scanner_id text NOT NULL CHECK (length(scanner_id) BETWEEN 1 AND 128),
    scanner_version text NOT NULL CHECK (length(scanner_version) BETWEEN 1 AND 128),
    verdict text NOT NULL CHECK (verdict IN ('clean','blocked','unavailable')),
    completed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id,workspace_id,upload_id,id),
    FOREIGN KEY (organization_id,workspace_id,upload_id) REFERENCES quarantined_uploads(organization_id,workspace_id,id)
);
ALTER TABLE quarantine_scan_receipts ENABLE ROW LEVEL SECURITY;
CREATE POLICY screening_organization_read ON quarantine_scan_receipts FOR SELECT
    USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY screening_organization_insert ON quarantine_scan_receipts FOR INSERT
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
CREATE INDEX screening_recent ON quarantine_scan_receipts(organization_id,workspace_id,upload_id,completed_at DESC,id);
