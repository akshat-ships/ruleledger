-- Client approvers and approval delivery (M10d). A client approver is a principal with no sign-in and no workspace
-- membership: they can only ever act through a single-change link, issued for one step of one change, stored as a
-- hash, single use and expiring. Alerts (step opened, reminder, escalation) are now delivered, and the delivery is
-- recorded on the alert so a retry never sends twice.
-- Only provisioning (SCIM) creates principals (0055). The one exception: the governance service may create a client
-- approver, whose id has a reserved prefix that can never be signed in to or given a workspace membership.
CREATE POLICY client_approver_insert ON principals FOR INSERT
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true) AND id LIKE 'rl-client-%' AND active);
ALTER TABLE identity_bindings ADD CONSTRAINT identity_bindings_no_client_approver CHECK (principal_id NOT LIKE 'rl-client-%');
ALTER TABLE workspace_memberships ADD CONSTRAINT workspace_memberships_no_client_approver CHECK (principal_id NOT LIKE 'rl-client-%');

CREATE TABLE external_approvers (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    principal_id text NOT NULL,
    display_name text NOT NULL CHECK (length(display_name) BETWEEN 1 AND 120),
    company text NOT NULL CHECK (length(company) BETWEEN 1 AND 120),
    email text NOT NULL CHECK (length(email) BETWEEN 3 AND 320),
    active boolean NOT NULL DEFAULT true,
    added_by text NOT NULL,
    added_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, principal_id),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id),
    CHECK (principal_id LIKE 'rl-client-%'),
    FOREIGN KEY (organization_id, added_by) REFERENCES principals(organization_id, id)
);
CREATE UNIQUE INDEX external_approvers_one_email ON external_approvers (organization_id, workspace_id, lower(email)) WHERE active;

-- Whether a client step may read the evidence passages (the owner decides; default: statement and dates only).
ALTER TABLE approval_chain_steps ADD COLUMN share_evidence boolean NOT NULL DEFAULT false;

CREATE TABLE approval_links (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    token_sha256 text NOT NULL CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
    candidate_id text NOT NULL,
    step_name text NOT NULL,
    principal_id text NOT NULL,
    issued_by text,               -- NULL: sent by Ruleledger to the approver's address; else the owner who copied it
    issued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    used_at timestamptz,
    revoked_at timestamptz,
    PRIMARY KEY (organization_id, token_sha256),
    FOREIGN KEY (organization_id, workspace_id, candidate_id) REFERENCES candidate_chains(organization_id, workspace_id, candidate_id),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id),
    FOREIGN KEY (organization_id, issued_by) REFERENCES principals(organization_id, id),
    CHECK (expires_at > issued_at)
);
CREATE UNIQUE INDEX approval_links_one_live ON approval_links (organization_id, workspace_id, candidate_id, step_name, principal_id)
    WHERE used_at IS NULL AND revoked_at IS NULL;

-- How a vote was cast: in the app, or through a link (sent by Ruleledger, or copied by an owner).
ALTER TABLE candidate_approval_votes ADD COLUMN via text NOT NULL DEFAULT 'app' CHECK (via IN ('app', 'link', 'shared_link'));

ALTER TABLE candidate_step_alerts DROP CONSTRAINT candidate_step_alerts_kind_check;
ALTER TABLE candidate_step_alerts ADD CONSTRAINT candidate_step_alerts_kind_check CHECK (kind IN ('opened', 'reminder', 'escalation'));
ALTER TABLE candidate_step_alerts ADD COLUMN delivered_at timestamptz;
ALTER TABLE candidate_step_alerts ADD COLUMN delivered_to integer CHECK (delivered_to >= 0);
-- Alerts recorded before delivery existed are treated as already settled; nobody is told about old deadlines.
UPDATE candidate_step_alerts SET delivered_at = recorded_at, delivered_to = 0;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['external_approvers','approval_links'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY organization_scope ON %I USING (organization_id=current_setting(''ruleledger.organization_id'',true)) WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
    END LOOP;
END $$;
