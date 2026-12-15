-- People from Microsoft Entra by directory sync (M37): Ruleledger reads the directory itself with an application
-- token (User.Read.All, GroupMember.Read.All) instead of waiting for Entra to push SCIM requests, which cannot reach a
-- deployment whose public entry is locked to a few addresses. It writes the same records SCIM does, so role mappings,
-- suspensions, identity bindings and erasure keep one implementation. Entra stays the only source of who works here:
-- department, job title and manager are copied, never edited in Ruleledger.

ALTER TABLE scim_users
    ADD COLUMN department text CHECK (department IS NULL OR length(department) <= 128),
    ADD COLUMN job_title text CHECK (job_title IS NULL OR length(job_title) <= 128),
    ADD COLUMN manager_user_id text,
    ADD COLUMN source text NOT NULL DEFAULT 'scim' CHECK (source IN ('scim','directory')),
    ADD COLUMN synced_at timestamptz,
    ADD FOREIGN KEY (organization_id, manager_user_id) REFERENCES scim_users(organization_id, id),
    ADD CHECK (manager_user_id IS DISTINCT FROM id);
CREATE INDEX scim_user_department ON scim_users (organization_id, lower(department)) WHERE deleted_at IS NULL;

ALTER TABLE scim_groups
    ADD COLUMN source text NOT NULL DEFAULT 'scim' CHECK (source IN ('scim','directory'));

-- Entra groups an administrator chose to bring in (for workspace roles). Only these groups are read; the directory
-- may hold thousands.
CREATE TABLE directory_groups (
    organization_id text NOT NULL,
    entra_group_id text NOT NULL CHECK (entra_group_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
    display_name text NOT NULL CHECK (length(btrim(display_name)) BETWEEN 1 AND 256),
    active boolean NOT NULL DEFAULT true,
    set_by text NOT NULL,
    set_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, entra_group_id),
    FOREIGN KEY (organization_id, set_by) REFERENCES principals(organization_id, id)
);

-- One row per sync: when, why, what changed, and a short fixed reason when it failed. Counts only, never names.
CREATE TABLE directory_sync_runs (
    organization_id text NOT NULL,
    id text NOT NULL,
    trigger text NOT NULL CHECK (trigger IN ('schedule','admin')),
    actor text NOT NULL CHECK (length(actor) BETWEEN 1 AND 200),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    status text NOT NULL DEFAULT 'running' CHECK (status IN ('running','succeeded','failed')),
    users_seen integer NOT NULL DEFAULT 0 CHECK (users_seen >= 0),
    users_added integer NOT NULL DEFAULT 0 CHECK (users_added >= 0),
    users_updated integer NOT NULL DEFAULT 0 CHECK (users_updated >= 0),
    users_retired integer NOT NULL DEFAULT 0 CHECK (users_retired >= 0),
    groups_synced integer NOT NULL DEFAULT 0 CHECK (groups_synced >= 0),
    error text CHECK (error IS NULL OR length(error) <= 300),
    PRIMARY KEY (organization_id, id),
    CHECK ((status = 'running') = (finished_at IS NULL)),
    CHECK ((status = 'failed') = (error IS NOT NULL))
);
CREATE INDEX directory_sync_recent ON directory_sync_runs (organization_id, started_at DESC);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['directory_groups','directory_sync_runs'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY organization_scope ON %I USING (organization_id=current_setting(''ruleledger.organization_id'',true))
            WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
    END LOOP;
END $$;
