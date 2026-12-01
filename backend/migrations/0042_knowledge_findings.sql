-- Owner-visible findings over published knowledge from a background scan: rules still in force whose
-- every source is superseded, and near-duplicate rules (nearest neighbours by embedding) that set
-- different values. Findings never change knowledge; owners act through candidate review.
CREATE TABLE knowledge_findings (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('outdated_source','value_disagreement')),
    version_id text NOT NULL,
    other_version_id text NOT NULL DEFAULT '',
    reason text NOT NULL CHECK (length(btrim(reason)) > 0),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','cleared','resolved','dismissed')),
    first_seen timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_seen timestamptz NOT NULL DEFAULT clock_timestamp(),
    decided_by text,
    decided_at timestamptz,
    rationale text,
    PRIMARY KEY (organization_id, workspace_id, id),
    UNIQUE (organization_id, workspace_id, kind, version_id, other_version_id),
    CHECK ((status IN ('resolved','dismissed')) = (decided_by IS NOT NULL)),
    CHECK ((decided_by IS NULL) = (decided_at IS NULL) AND (decided_by IS NULL) = (rationale IS NULL)),
    FOREIGN KEY (organization_id, workspace_id, version_id) REFERENCES claim_versions(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, decided_by) REFERENCES principals(organization_id, id)
);
CREATE INDEX knowledge_findings_open ON knowledge_findings (organization_id, workspace_id, status, first_seen);
ALTER TABLE knowledge_findings ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_read ON knowledge_findings FOR SELECT
    USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY organization_insert ON knowledge_findings FOR INSERT
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY organization_update ON knowledge_findings FOR UPDATE
    USING (organization_id=current_setting('ruleledger.organization_id',true))
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
