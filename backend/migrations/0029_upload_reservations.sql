-- Durable intent precedes any object write. Completion is inferred from the
-- admitted upload in the same scope, never from an unverified object alone.
CREATE TABLE upload_reservations (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    submitted_by text NOT NULL,
    request_key text NOT NULL CHECK (length(request_key) BETWEEN 1 AND 128),
    title text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    media_type text NOT NULL CHECK (media_type IN ('text/plain','text/markdown','application/pdf',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'application/vnd.openxmlformats-officedocument.presentationml.presentation')),
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    size_bytes integer NOT NULL CHECK (size_bytes BETWEEN 1 AND CASE WHEN media_type IN ('text/plain','text/markdown') THEN 65536 ELSE 1048576 END),
    bucket text NOT NULL CHECK (length(bucket) BETWEEN 3 AND 63),
    reserved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id,workspace_id,id),
    UNIQUE (organization_id,workspace_id,submitted_by,request_key),
    FOREIGN KEY (organization_id,workspace_id,submitted_by) REFERENCES workspace_memberships(organization_id,workspace_id,principal_id)
);
ALTER TABLE upload_reservations ENABLE ROW LEVEL SECURITY;
CREATE POLICY reservation_read ON upload_reservations FOR SELECT USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY reservation_insert ON upload_reservations FOR INSERT WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
