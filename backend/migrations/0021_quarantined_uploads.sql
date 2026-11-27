-- Inert owner-submitted text. No trigger, ingestion job, evidence grant or model call.
CREATE TABLE quarantined_uploads (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    submitted_by text NOT NULL,
    request_key text NOT NULL CHECK (length(request_key) BETWEEN 1 AND 128),
    title text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    media_type text NOT NULL CHECK (media_type IN ('text/plain','text/markdown')),
    payload bytea NOT NULL CHECK (octet_length(payload) BETWEEN 1 AND 65536),
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    submitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL DEFAULT 'quarantined' CHECK (status='quarantined'),
    PRIMARY KEY (organization_id,workspace_id,id),
    UNIQUE (organization_id,workspace_id,submitted_by,request_key),
    FOREIGN KEY (organization_id,workspace_id,submitted_by) REFERENCES workspace_memberships(organization_id,workspace_id,principal_id)
);
ALTER TABLE quarantined_uploads ENABLE ROW LEVEL SECURITY;
CREATE POLICY quarantine_organization_read ON quarantined_uploads FOR SELECT
    USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY quarantine_organization_insert ON quarantined_uploads FOR INSERT
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
CREATE INDEX quarantine_owner_inventory ON quarantined_uploads(organization_id,workspace_id,submitted_by,submitted_at DESC,id);
