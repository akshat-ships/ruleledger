-- Requests are not scheduler connections and cannot grant source access.
CREATE TABLE connector_onboarding_requests (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    collection_id text NOT NULL CHECK (length(collection_id) BETWEEN 1 AND 512 AND collection_id ~ '^[A-Za-z0-9_!.-]+$' AND collection_id NOT IN ('.','..')),
    requested_by text NOT NULL,
    requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id,workspace_id,id),
    UNIQUE (organization_id,workspace_id,collection_id),
    FOREIGN KEY (organization_id,workspace_id) REFERENCES workspaces(organization_id,id),
    FOREIGN KEY (organization_id,requested_by) REFERENCES principals(organization_id,id)
);
ALTER TABLE connector_onboarding_requests ENABLE ROW LEVEL SECURITY;
CREATE POLICY onboarding_read ON connector_onboarding_requests FOR SELECT USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY onboarding_insert ON connector_onboarding_requests FOR INSERT WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
