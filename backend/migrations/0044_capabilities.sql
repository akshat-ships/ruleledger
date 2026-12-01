-- Optional per-workspace capabilities (disabled unless an owner enables them), owner-approved
-- bindings from capability parameters to catalog rules (topic + label; scope is resolved at
-- lookup), and a log of calculations with the exact rule versions they used.
CREATE TABLE workspace_capabilities (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    capability text NOT NULL CHECK (capability ~ '^[a-z][a-z0-9_]{1,30}$'),
    enabled_by text NOT NULL,
    enabled_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, capability),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id),
    FOREIGN KEY (organization_id, enabled_by) REFERENCES principals(organization_id, id)
);
CREATE TABLE capability_bindings (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    capability text NOT NULL,
    parameter text NOT NULL CHECK (length(parameter) BETWEEN 3 AND 80),
    topic_id text NOT NULL,
    normalized_label text NOT NULL,
    bound_by text NOT NULL,
    bound_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, capability, parameter),
    FOREIGN KEY (organization_id, workspace_id, capability) REFERENCES workspace_capabilities(organization_id, workspace_id, capability),
    FOREIGN KEY (organization_id, workspace_id, topic_id) REFERENCES knowledge_topics(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, bound_by) REFERENCES principals(organization_id, id)
);
CREATE TABLE capability_calculations (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    capability text NOT NULL,
    calculator text NOT NULL,
    principal_id text NOT NULL,
    inputs jsonb NOT NULL CHECK (jsonb_typeof(inputs) = 'object'),
    outcome jsonb NOT NULL CHECK (jsonb_typeof(outcome) = 'object'),
    version_ids text[] NOT NULL,
    valid_at timestamptz NOT NULL,
    known_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id, capability) REFERENCES workspace_capabilities(organization_id, workspace_id, capability),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id)
);
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['workspace_capabilities','capability_bindings','capability_calculations'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('CREATE POLICY organization_read ON %I FOR SELECT USING (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
        EXECUTE format('CREATE POLICY organization_insert ON %I FOR INSERT WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
    END LOOP;
    EXECUTE 'CREATE POLICY organization_update ON capability_bindings FOR UPDATE USING (organization_id=current_setting(''ruleledger.organization_id'',true)) WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))';
END $$;
