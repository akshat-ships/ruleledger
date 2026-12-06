-- Organization administrators (M23). People, roles, suspensions, chat-account links, retention and operations move
-- from the operator's command line into the app for these people. Who is an administrator is granted only from the
-- command line (`grant-admin`), so the root of trust stays outside the app.
CREATE TABLE organization_admins (
    organization_id text NOT NULL,
    principal_id text NOT NULL,
    granted_by text NOT NULL CHECK (length(btrim(granted_by)) BETWEEN 1 AND 200),
    granted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (organization_id, principal_id),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id)
);
ALTER TABLE organization_admins ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON organization_admins
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));
