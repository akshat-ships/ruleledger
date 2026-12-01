-- Owner-managed entities (clients, vendors, materials, cost centres) and their aliases.
-- Names resolve to one canonical entity per kind; merges and alias removals are recorded,
-- never deleted. Client scopes of catalog claims and rule lookups use canonical names.
CREATE TABLE entities (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('client','vendor','material','cost_centre')),
    canonical_name text NOT NULL CHECK (length(btrim(canonical_name)) BETWEEN 1 AND 200),
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    merged_into text,
    merged_by text,
    merged_at timestamptz,
    PRIMARY KEY (organization_id, workspace_id, id),
    CHECK ((merged_into IS NULL) = (merged_by IS NULL) AND (merged_by IS NULL) = (merged_at IS NULL)),
    CHECK (merged_into IS NULL OR merged_into <> id),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id),
    FOREIGN KEY (organization_id, workspace_id, merged_into) REFERENCES entities(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, created_by) REFERENCES principals(organization_id, id),
    FOREIGN KEY (organization_id, merged_by) REFERENCES principals(organization_id, id)
);
CREATE TABLE entity_aliases (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    entity_id text NOT NULL,
    kind text NOT NULL,
    alias text NOT NULL CHECK (length(btrim(alias)) BETWEEN 1 AND 200),
    normalized text NOT NULL CHECK (length(normalized) BETWEEN 1 AND 200),
    added_by text NOT NULL,
    added_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    removed_by text,
    removed_at timestamptz,
    PRIMARY KEY (organization_id, workspace_id, entity_id, normalized),
    CHECK ((removed_by IS NULL) = (removed_at IS NULL)),
    FOREIGN KEY (organization_id, workspace_id, entity_id) REFERENCES entities(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, added_by) REFERENCES principals(organization_id, id),
    FOREIGN KEY (organization_id, removed_by) REFERENCES principals(organization_id, id)
);
-- One active owner of a normalized name per kind in a workspace.
CREATE UNIQUE INDEX entity_alias_unique ON entity_aliases (organization_id, workspace_id, kind, normalized) WHERE removed_at IS NULL;
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['entities','entity_aliases'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('CREATE POLICY organization_read ON %I FOR SELECT USING (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
        EXECUTE format('CREATE POLICY organization_insert ON %I FOR INSERT WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
        EXECUTE format('CREATE POLICY organization_update ON %I FOR UPDATE USING (organization_id=current_setting(''ruleledger.organization_id'',true)) WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
    END LOOP;
END $$;
