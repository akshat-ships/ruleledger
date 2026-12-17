-- The pilot's baseline (M50, ADR-121): numbers the process owner measured before Ruleledger, so the Value page can
-- compare like with like. Ruleledger measures the "now" side itself where it can; for rework, which it can't see,
-- the owner records the later measurement too, and the page says so. One row per metric, updated in place; every
-- change is in the governance audit.
CREATE TABLE value_baselines (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    metric text NOT NULL CHECK (metric IN ('lookup_minutes','expert_questions_per_week','decision_to_live_days','rework_per_month')),
    before_value numeric NOT NULL CHECK (before_value >= 0 AND before_value <= 100000),
    before_basis text NOT NULL CHECK (length(btrim(before_basis)) BETWEEN 1 AND 500),
    measured_on date NOT NULL,
    now_value numeric CHECK (now_value IS NULL OR (now_value >= 0 AND now_value <= 100000)),
    now_measured_on date,
    set_by text NOT NULL,
    set_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, metric),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id),
    FOREIGN KEY (organization_id, set_by) REFERENCES principals(organization_id, id),
    CHECK ((now_value IS NULL) = (now_measured_on IS NULL)),
    CHECK (now_value IS NULL OR metric = 'rework_per_month')  -- the others are measured by Ruleledger
);
ALTER TABLE value_baselines ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON value_baselines
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));
