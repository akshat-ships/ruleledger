-- Who may read an uploaded document (M21). Until now a released upload was readable by its owner and optionally
-- one reviewer for 24 hours, and nothing widened or renewed that, so rules published from SOPs were never answered
-- for the people who follow them. An owner now records an audience per non-connector source; the worker keeps
-- per-person grants in step with workspace membership. Connector sources keep their provider's own access.
CREATE TABLE source_audiences (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    source_id text NOT NULL CHECK (source_id NOT LIKE 'connector:%'),
    audience text NOT NULL CHECK (audience IN ('workspace','reviewers','owners')),
    set_by text NOT NULL,
    set_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 3 AND 500),
    PRIMARY KEY (organization_id, workspace_id, source_id),
    FOREIGN KEY (organization_id, workspace_id, source_id) REFERENCES workspace_sources(organization_id, workspace_id, source_id),
    FOREIGN KEY (organization_id, set_by) REFERENCES principals(organization_id, id)
);
ALTER TABLE source_audiences ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON source_audiences
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));
