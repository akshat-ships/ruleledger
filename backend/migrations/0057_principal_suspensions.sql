-- Immediate suspension of one person (M9d). Suspending deactivates the person, every identity link and every
-- workspace membership at once; this table records it, and SCIM provisioning treats a suspended person as
-- inactive, so a sync from Entra cannot re-enable them. Lifting restores what was active before.
CREATE TABLE principal_suspensions (
    organization_id text NOT NULL,
    id text NOT NULL,
    principal_id text NOT NULL,
    suspended_by text NOT NULL,
    reason text NOT NULL CHECK (length(reason) BETWEEN 3 AND 500),
    reference text CHECK (reference IS NULL OR length(reference) <= 120),
    suspended_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    prior jsonb NOT NULL,
    lifted_by text,
    lifted_reason text CHECK (lifted_reason IS NULL OR length(lifted_reason) BETWEEN 3 AND 500),
    lifted_at timestamptz,
    PRIMARY KEY (organization_id, id),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id),
    CHECK ((lifted_at IS NULL) = (lifted_by IS NULL) AND (lifted_at IS NULL) = (lifted_reason IS NULL))
);
CREATE UNIQUE INDEX principal_suspensions_one_active ON principal_suspensions (organization_id, principal_id) WHERE lifted_at IS NULL;
ALTER TABLE principal_suspensions ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON principal_suspensions
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));
