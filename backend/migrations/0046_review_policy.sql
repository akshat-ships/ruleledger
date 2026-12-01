-- Risk-based review policy: owner-set risk per catalog topic, and registered topic owners per
-- scope ('*' = every scope, '{}' = the general rule, or a canonical applicability such as
-- {"client":"Northwind"}). Ownership is revoked, never deleted, so decisions stay auditable.
CREATE TABLE topic_policies (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    topic_id text NOT NULL,
    risk text NOT NULL CHECK (risk IN ('normal','high')),
    rationale text NOT NULL CHECK (length(btrim(rationale)) BETWEEN 1 AND 2000),
    set_by text NOT NULL,
    set_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, topic_id),
    FOREIGN KEY (organization_id, workspace_id, topic_id) REFERENCES knowledge_topics(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, set_by) REFERENCES principals(organization_id, id)
);
CREATE TABLE topic_owners (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    topic_id text NOT NULL,
    scope_key text NOT NULL CHECK (scope_key = '*' OR scope_key LIKE '{%}'),
    principal_id text NOT NULL,
    granted_by text NOT NULL,
    granted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    revoked_by text,
    revoked_at timestamptz,
    PRIMARY KEY (organization_id, workspace_id, topic_id, scope_key, principal_id),
    CHECK ((revoked_by IS NULL) = (revoked_at IS NULL)),
    FOREIGN KEY (organization_id, workspace_id, topic_id) REFERENCES knowledge_topics(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id, principal_id) REFERENCES workspace_memberships(organization_id, workspace_id, principal_id),
    FOREIGN KEY (organization_id, granted_by) REFERENCES principals(organization_id, id),
    FOREIGN KEY (organization_id, revoked_by) REFERENCES principals(organization_id, id)
);
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['topic_policies','topic_owners'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('CREATE POLICY organization_read ON %I FOR SELECT USING (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
        EXECUTE format('CREATE POLICY organization_insert ON %I FOR INSERT WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
        EXECUTE format('CREATE POLICY organization_update ON %I FOR UPDATE USING (organization_id=current_setting(''ruleledger.organization_id'',true)) WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
    END LOOP;
END $$;
