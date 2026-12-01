-- Typed values, knowledge kinds, source lifecycle and owner-visible conflicts.
-- Additive only: existing rows default to untyped rules from current sources.
ALTER TABLE candidates ADD COLUMN kind text NOT NULL DEFAULT 'rule'
    CHECK (kind IN ('rule','procedure','definition','practice'));
ALTER TABLE candidates ADD COLUMN typed_value jsonb
    CHECK (typed_value IS NULL OR jsonb_typeof(typed_value) = 'object');
ALTER TABLE claim_versions ADD COLUMN kind text NOT NULL DEFAULT 'rule'
    CHECK (kind IN ('rule','procedure','definition','practice'));
ALTER TABLE claim_versions ADD COLUMN typed_value jsonb
    CHECK (typed_value IS NULL OR jsonb_typeof(typed_value) = 'object');
-- Status is owner-approved like rank; only 'current' sources can win resolution.
ALTER TABLE source_authority ADD COLUMN status text NOT NULL DEFAULT 'current'
    CHECK (status IN ('current','superseded','draft'));

CREATE TABLE knowledge_conflicts (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    claim_id text NOT NULL,
    candidate_id text NOT NULL,
    version_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('value','practice_vs_rule')),
    authoritative text NOT NULL CHECK (authoritative IN ('candidate','version')),
    reason text NOT NULL CHECK (length(btrim(reason)) > 0),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved','dismissed')),
    opened_by text NOT NULL,
    opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    decided_by text,
    decided_at timestamptz,
    rationale text,
    PRIMARY KEY (organization_id, workspace_id, id),
    UNIQUE (organization_id, workspace_id, candidate_id, version_id, kind),
    CHECK ((status = 'open') = (decided_by IS NULL)),
    CHECK ((decided_by IS NULL) = (decided_at IS NULL) AND (decided_by IS NULL) = (rationale IS NULL)),
    FOREIGN KEY (organization_id, workspace_id, claim_id) REFERENCES claims(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id, candidate_id) REFERENCES candidates(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id, version_id) REFERENCES claim_versions(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, opened_by) REFERENCES principals(organization_id, id),
    FOREIGN KEY (organization_id, decided_by) REFERENCES principals(organization_id, id)
);
CREATE INDEX knowledge_conflicts_open ON knowledge_conflicts (organization_id, workspace_id, status, opened_at);
-- Organization fence for owner/reviewer services, matching 0018.
ALTER TABLE knowledge_conflicts ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_read ON knowledge_conflicts FOR SELECT
    USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY organization_insert ON knowledge_conflicts FOR INSERT
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY organization_update ON knowledge_conflicts FOR UPDATE
    USING (organization_id=current_setting('ruleledger.organization_id',true))
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
