-- Where and how each person receives change notifications. Contacts are maintained by owners
-- (later by SCIM); messages carry no rule text, only a link into the permission-checked app.
CREATE TABLE principal_contacts (
    organization_id text NOT NULL,
    principal_id text NOT NULL,
    channel text NOT NULL CHECK (channel IN ('email','teams')),
    address text NOT NULL CHECK (length(address) BETWEEN 3 AND 320),
    active boolean NOT NULL DEFAULT true,
    set_by text NOT NULL,
    set_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, principal_id, channel),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id),
    FOREIGN KEY (organization_id, set_by) REFERENCES principals(organization_id, id)
);
CREATE TABLE notification_preferences (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    principal_id text NOT NULL,
    mode text NOT NULL DEFAULT 'immediate' CHECK (mode IN ('immediate','daily_digest','in_app')),
    channel text NOT NULL DEFAULT 'email' CHECK (channel IN ('email','teams')),
    last_digest_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, principal_id),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id)
);
DO $$DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['principal_contacts','notification_preferences'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY organization_read ON %I FOR SELECT USING (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
    EXECUTE format('CREATE POLICY organization_insert ON %I FOR INSERT WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
    EXECUTE format('CREATE POLICY organization_update ON %I FOR UPDATE USING (organization_id=current_setting(''ruleledger.organization_id'',true)) WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
  END LOOP;
END$$;
