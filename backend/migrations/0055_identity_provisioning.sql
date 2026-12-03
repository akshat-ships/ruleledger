-- SCIM 2.0 provisioning from Microsoft Entra ID, group-based workspace roles, identity audit (M8a).
-- Users and groups are retired (deleted_at), never deleted; a principal keeps its history.

CREATE TABLE scim_users (
    organization_id text NOT NULL,
    id text NOT NULL,
    principal_id text NOT NULL,
    user_name text NOT NULL CHECK (length(btrim(user_name)) BETWEEN 1 AND 256),
    external_id text CHECK (external_id IS NULL OR external_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
    display_name text CHECK (display_name IS NULL OR length(display_name) <= 256),
    given_name text CHECK (given_name IS NULL OR length(given_name) <= 128),
    family_name text CHECK (family_name IS NULL OR length(family_name) <= 128),
    email text CHECK (email IS NULL OR length(email) <= 320),
    active boolean NOT NULL DEFAULT true,
    version integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    deleted_at timestamptz,
    PRIMARY KEY (organization_id, id),
    UNIQUE (organization_id, principal_id),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id)
);
CREATE UNIQUE INDEX scim_user_name ON scim_users (organization_id, lower(user_name)) WHERE deleted_at IS NULL;
CREATE UNIQUE INDEX scim_user_external ON scim_users (organization_id, external_id) WHERE deleted_at IS NULL AND external_id IS NOT NULL;

CREATE TABLE scim_groups (
    organization_id text NOT NULL,
    id text NOT NULL,
    display_name text NOT NULL CHECK (length(btrim(display_name)) BETWEEN 1 AND 256),
    external_id text CHECK (external_id IS NULL OR length(external_id) <= 256),
    version integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    deleted_at timestamptz,
    PRIMARY KEY (organization_id, id)
);
CREATE UNIQUE INDEX scim_group_name ON scim_groups (organization_id, lower(display_name)) WHERE deleted_at IS NULL;

CREATE TABLE scim_group_members (
    organization_id text NOT NULL,
    group_id text NOT NULL,
    user_id text NOT NULL,
    PRIMARY KEY (organization_id, group_id, user_id),
    FOREIGN KEY (organization_id, group_id) REFERENCES scim_groups(organization_id, id),
    FOREIGN KEY (organization_id, user_id) REFERENCES scim_users(organization_id, id)
);

CREATE TABLE group_role_mappings (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    group_id text NOT NULL,
    role text NOT NULL CHECK (role IN ('employee','reviewer','owner')),
    active boolean NOT NULL DEFAULT true,
    set_by text NOT NULL,
    set_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, group_id),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id),
    FOREIGN KEY (organization_id, group_id) REFERENCES scim_groups(organization_id, id)
);

CREATE TABLE identity_audit (
    organization_id text NOT NULL,
    id text NOT NULL,
    actor text NOT NULL CHECK (length(actor) BETWEEN 1 AND 200),
    action text NOT NULL CHECK (action ~ '^[a-z_]{3,60}$'),
    subject_type text NOT NULL CHECK (subject_type ~ '^[a-z_]{3,40}$'),
    subject_id text NOT NULL CHECK (length(subject_id) BETWEEN 1 AND 300),
    details jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(details) = 'object'),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, id)
);
CREATE INDEX identity_audit_time ON identity_audit (organization_id, recorded_at, id);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['scim_users','scim_groups','scim_group_members','group_role_mappings','identity_audit'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY organization_scope ON %I USING (organization_id=current_setting(''ruleledger.organization_id'',true))
            WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
    END LOOP;
END $$;

-- SCIM writes people, their identity bindings and memberships. These write policies apply only to members of
-- the NOLOGIN group role `ruleledger_provisioning`, which deployment grants to the SCIM database role alone, so no
-- other role gains any write path to these tables (they keep their read and row-lock policies).
DO $$
DECLARE t text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ruleledger_provisioning') THEN
        CREATE ROLE ruleledger_provisioning NOLOGIN NOINHERIT;
    END IF;
    FOREACH t IN ARRAY ARRAY['principals','identity_bindings','workspace_memberships'] LOOP
        EXECUTE format('CREATE POLICY provisioning_insert ON %I FOR INSERT TO ruleledger_provisioning
            WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
        EXECUTE format('CREATE POLICY provisioning_update ON %I FOR UPDATE TO ruleledger_provisioning
            USING (organization_id=current_setting(''ruleledger.organization_id'',true))
            WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
    END LOOP;
END $$;
