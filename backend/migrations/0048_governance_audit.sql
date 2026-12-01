-- Append-only governance audit: every administrative change (policy, ownership, authority,
-- capabilities, entities, decisions on proposals, conflicts and findings) writes one row in the
-- same transaction. Rows carry identifiers, actions and rationales, never rule text.
CREATE TABLE governance_audit (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    actor_id text NOT NULL,
    action text NOT NULL CHECK (action ~ '^[a-z_]{3,60}$'),
    subject_type text NOT NULL CHECK (subject_type ~ '^[a-z_]{3,40}$'),
    subject_id text NOT NULL CHECK (length(subject_id) BETWEEN 1 AND 300),
    details jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(details) = 'object'),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id),
    FOREIGN KEY (organization_id, actor_id) REFERENCES principals(organization_id, id)
);
CREATE INDEX governance_audit_time ON governance_audit (organization_id, workspace_id, recorded_at, id);
CREATE FUNCTION governance_audit_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'governance_audit is append-only';
END $$;
CREATE TRIGGER governance_audit_no_change BEFORE UPDATE OR DELETE ON governance_audit
    FOR EACH ROW EXECUTE FUNCTION governance_audit_append_only();
ALTER TABLE governance_audit ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_read ON governance_audit FOR SELECT
    USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY organization_insert ON governance_audit FOR INSERT
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));

-- Review response targets in working days, per workspace (defaults apply without a row).
CREATE TABLE review_targets (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    high_risk_days smallint NOT NULL CHECK (high_risk_days BETWEEN 1 AND 30),
    normal_days smallint NOT NULL CHECK (normal_days BETWEEN 1 AND 60),
    set_by text NOT NULL,
    set_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id),
    FOREIGN KEY (organization_id, set_by) REFERENCES principals(organization_id, id)
);
ALTER TABLE review_targets ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_read ON review_targets FOR SELECT USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY organization_insert ON review_targets FOR INSERT WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY organization_update ON review_targets FOR UPDATE USING (organization_id=current_setting('ruleledger.organization_id',true))
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
