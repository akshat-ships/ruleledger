-- Approval chains (M10c): who must agree before the final reviewer may publish. A chain is defined per workspace
-- and risk level and never edited: changing it creates a new version and retires the old one, so a change in
-- progress keeps the chain it started with, and an audit can say which chain applied. Votes are one per person
-- per change (nobody approves two steps); deadlines remind and escalate, never approve.
CREATE TABLE approval_chains (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    risk text NOT NULL CHECK (risk IN ('normal', 'high')),
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    retired_at timestamptz,
    PRIMARY KEY (organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id),
    FOREIGN KEY (organization_id, created_by) REFERENCES principals(organization_id, id)
);
CREATE UNIQUE INDEX approval_chains_one_current ON approval_chains (organization_id, workspace_id, risk) WHERE retired_at IS NULL;
CREATE TABLE approval_chain_steps (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    chain_id text NOT NULL,
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 60),
    position integer NOT NULL CHECK (position BETWEEN 1 AND 8),
    required integer NOT NULL CHECK (required BETWEEN 1 AND 20),
    deadline_days integer NOT NULL CHECK (deadline_days BETWEEN 1 AND 30),
    escalate_to text,
    external boolean NOT NULL DEFAULT false,
    PRIMARY KEY (organization_id, workspace_id, chain_id, name),
    FOREIGN KEY (organization_id, workspace_id, chain_id) REFERENCES approval_chains(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, escalate_to) REFERENCES principals(organization_id, id)
);
CREATE TABLE approval_chain_members (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    chain_id text NOT NULL,
    step_name text NOT NULL,
    principal_id text NOT NULL,
    PRIMARY KEY (organization_id, workspace_id, chain_id, step_name, principal_id),
    FOREIGN KEY (organization_id, workspace_id, chain_id, step_name) REFERENCES approval_chain_steps(organization_id, workspace_id, chain_id, name),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id)
);
CREATE TABLE candidate_chains (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    candidate_id text NOT NULL,
    chain_id text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL DEFAULT 'in_progress' CHECK (status IN ('in_progress', 'approved', 'rejected')),
    closed_at timestamptz,
    PRIMARY KEY (organization_id, workspace_id, candidate_id),
    FOREIGN KEY (organization_id, workspace_id, candidate_id) REFERENCES candidates(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id, chain_id) REFERENCES approval_chains(organization_id, workspace_id, id),
    CHECK ((status = 'in_progress') = (closed_at IS NULL))
);
CREATE TABLE candidate_approval_votes (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    candidate_id text NOT NULL,
    principal_id text NOT NULL,
    step_name text NOT NULL,
    approve boolean NOT NULL,
    on_behalf_of text,
    rationale text NOT NULL CHECK (length(rationale) BETWEEN 1 AND 2000),
    review_digest text NOT NULL CHECK (review_digest ~ '^[0-9a-f]{64}$'),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, candidate_id, principal_id),
    FOREIGN KEY (organization_id, workspace_id, candidate_id) REFERENCES candidate_chains(organization_id, workspace_id, candidate_id),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id)
);
CREATE TABLE candidate_approval_delegations (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    candidate_id text NOT NULL,
    step_name text NOT NULL,
    principal_id text NOT NULL,
    delegate_id text NOT NULL,
    rationale text NOT NULL CHECK (length(rationale) BETWEEN 1 AND 2000),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, candidate_id, step_name, principal_id),
    FOREIGN KEY (organization_id, workspace_id, candidate_id) REFERENCES candidate_chains(organization_id, workspace_id, candidate_id),
    FOREIGN KEY (organization_id, delegate_id) REFERENCES principals(organization_id, id),
    CHECK (principal_id <> delegate_id)
);
CREATE TABLE candidate_step_alerts (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    candidate_id text NOT NULL,
    step_name text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('reminder', 'escalation')),
    due_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, candidate_id, step_name, kind),
    FOREIGN KEY (organization_id, workspace_id, candidate_id) REFERENCES candidate_chains(organization_id, workspace_id, candidate_id)
);
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['approval_chains','approval_chain_steps','approval_chain_members','candidate_chains',
                             'candidate_approval_votes','candidate_approval_delegations','candidate_step_alerts'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY organization_scope ON %I USING (organization_id=current_setting(''ruleledger.organization_id'',true)) WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
    END LOOP;
END $$;
-- Roles that read a workspace's time zone (governance API, worker) see only their organization's workspaces.
ALTER TABLE workspaces ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON workspaces
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));
