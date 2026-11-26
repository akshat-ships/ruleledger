-- One explicitly selected collection per connection, with a fenced cursor.
CREATE TABLE connector_connections (
    organization_id text NOT NULL,
    id text NOT NULL,
    workspace_id text NOT NULL,
    provider text NOT NULL,
    collection_id text NOT NULL,
    identity_issuer text NOT NULL,
    approved_by text NOT NULL,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','degraded','disconnected','access_revoked')),
    cursor text,
    generation bigint NOT NULL DEFAULT 0 CHECK (generation>=0),
    last_success_at timestamptz,
    PRIMARY KEY (organization_id,id),
    UNIQUE (organization_id,workspace_id,provider,collection_id),
    FOREIGN KEY (organization_id,workspace_id) REFERENCES workspaces(organization_id,id),
    FOREIGN KEY (organization_id,approved_by) REFERENCES principals(organization_id,id)
);
CREATE TABLE connector_resources (
    organization_id text NOT NULL,
    connection_id text NOT NULL,
    provider_resource_id text NOT NULL,
    source_id text NOT NULL,
    current_revision_id text,
    status text NOT NULL CHECK (status IN ('active','deleted','access_revoked')),
    observed_at timestamptz NOT NULL,
    PRIMARY KEY (organization_id,connection_id,provider_resource_id),
    UNIQUE (organization_id,source_id),
    FOREIGN KEY (organization_id,connection_id) REFERENCES connector_connections(organization_id,id),
    FOREIGN KEY (organization_id,source_id) REFERENCES source_resources(organization_id,id),
    FOREIGN KEY (organization_id,source_id,current_revision_id) REFERENCES source_revisions(organization_id,source_id,id),
    CHECK ((status='active')=(current_revision_id IS NOT NULL))
);
CREATE TABLE connector_changes (
    organization_id text NOT NULL,
    connection_id text NOT NULL,
    provider_resource_id text NOT NULL,
    generation bigint NOT NULL,
    status text NOT NULL CHECK (status IN ('active','deleted','access_revoked')),
    revision_id text,
    observed_at timestamptz NOT NULL,
    PRIMARY KEY (organization_id,connection_id,provider_resource_id,generation),
    FOREIGN KEY (organization_id,connection_id,provider_resource_id) REFERENCES connector_resources(organization_id,connection_id,provider_resource_id)
);
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['connector_connections','connector_resources','connector_changes'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('CREATE POLICY organization_scope ON %I USING (organization_id=current_setting(''ruleledger.organization_id'',true)) WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
    END LOOP;
END $$;
