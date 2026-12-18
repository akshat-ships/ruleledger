-- Attachments of email collected from a connected mailbox (M54). The mailbox connector already downloads the whole
-- message; until now only its text was read. Each readable attachment (PDF, Word, Excel, PowerPoint, CSV, image)
-- becomes a source of its own, readable by exactly the people who can read the email, for as long as they can: its
-- access is renewed and revoked with the email's, and it is marked deleted when the email is deleted, moved out of the
-- folder, or edited to drop it.
CREATE TABLE connector_attachments (
    organization_id text NOT NULL,
    connection_id text NOT NULL,
    provider_resource_id text NOT NULL,  -- the email
    position integer NOT NULL CHECK (position BETWEEN 1 AND 10),
    source_id text NOT NULL,
    revision_id text NOT NULL,
    name text CHECK (name IS NULL OR length(name) BETWEEN 1 AND 200),
    status text NOT NULL CHECK (status IN ('active','deleted','access_revoked')),
    observed_at timestamptz NOT NULL,
    PRIMARY KEY (organization_id, connection_id, provider_resource_id, position),
    UNIQUE (organization_id, source_id),
    FOREIGN KEY (organization_id, connection_id, provider_resource_id)
        REFERENCES connector_resources(organization_id, connection_id, provider_resource_id),
    FOREIGN KEY (organization_id, source_id) REFERENCES source_resources(organization_id, id),
    FOREIGN KEY (organization_id, source_id, revision_id) REFERENCES source_revisions(organization_id, source_id, id)
);
ALTER TABLE connector_attachments ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON connector_attachments
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));
