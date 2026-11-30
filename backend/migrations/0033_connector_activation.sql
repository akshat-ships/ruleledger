-- Immutable, scope-bound activation audit; no credential material is stored here.
ALTER TABLE connector_onboarding_requests ADD UNIQUE (organization_id,workspace_id,id,collection_id);
ALTER TABLE connector_connections ADD UNIQUE (organization_id,workspace_id,id,provider,collection_id);
CREATE TABLE connector_activations (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    request_id text NOT NULL,
    connection_id text NOT NULL,
    provider text NOT NULL CHECK (provider='microsoft-drive'),
    collection_id text NOT NULL,
    tenant_id uuid NOT NULL,
    broker_registration_id uuid NOT NULL,
    verified_at timestamptz NOT NULL,
    activated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id,workspace_id,request_id),
    UNIQUE (organization_id,connection_id),
    FOREIGN KEY (organization_id,workspace_id,request_id,collection_id)
        REFERENCES connector_onboarding_requests(organization_id,workspace_id,id,collection_id),
    FOREIGN KEY (organization_id,workspace_id,request_id)
        REFERENCES connector_admin_reviews(organization_id,workspace_id,request_id),
    FOREIGN KEY (organization_id,workspace_id,connection_id,provider,collection_id)
        REFERENCES connector_connections(organization_id,workspace_id,id,provider,collection_id)
);
ALTER TABLE connector_activations ENABLE ROW LEVEL SECURITY;
CREATE POLICY activation_read ON connector_activations FOR SELECT
    USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY activation_insert ON connector_activations FOR INSERT
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
