ALTER TABLE upload_reservations ALTER COLUMN bucket DROP NOT NULL;
ALTER TABLE upload_reservations ADD COLUMN transport text NOT NULL DEFAULT 'whole' CHECK (transport IN ('whole','multipart'));
ALTER TABLE upload_reservations ADD CHECK (bucket IS NOT NULL OR transport='multipart');
CREATE TABLE upload_parts (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    upload_id text NOT NULL,
    part_index integer NOT NULL CHECK (part_index BETWEEN 0 AND 3),
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    payload bytea NOT NULL CHECK (octet_length(payload) BETWEEN 1 AND 262144),
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id,workspace_id,upload_id,part_index),
    FOREIGN KEY (organization_id,workspace_id,upload_id) REFERENCES upload_reservations(organization_id,workspace_id,id)
);
ALTER TABLE upload_parts ENABLE ROW LEVEL SECURITY;
CREATE POLICY part_read ON upload_parts FOR SELECT USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY part_insert ON upload_parts FOR INSERT WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
