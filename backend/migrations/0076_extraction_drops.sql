-- Items the model proposed that could not be checked against the text (ADR-105). Kept for owners to judge
-- instead of being dropped silently; a dropped real change is a missed change. Unverified model text: shown
-- only to owners who can read the revision, never used as evidence. A "real change" decision creates an
-- ordinary proposal whose quote is the passage itself.
CREATE TABLE extraction_drops (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    run_id text NOT NULL,
    source_id text NOT NULL,
    revision_id text NOT NULL,
    locator text,
    kind text CHECK (kind IS NULL OR kind IN ('rule','procedure','definition','practice','proposed_change')),
    statement text CHECK (statement IS NULL OR length(statement) BETWEEN 1 AND 1000),
    reason text NOT NULL CHECK (reason IN ('schema','fields','evidence','date','value')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    decision text CHECK (decision IS NULL OR decision IN ('not_a_change','real_change')),
    decided_by text,
    decided_at timestamptz,
    proposal_id text,
    PRIMARY KEY (organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id, run_id) REFERENCES extraction_runs(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, source_id, revision_id, locator) REFERENCES canonical_blocks(organization_id, source_id, revision_id, locator),
    FOREIGN KEY (organization_id, workspace_id, proposal_id) REFERENCES extraction_proposals(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, decided_by) REFERENCES principals(organization_id, id),
    CHECK ((decision IS NULL) = (decided_by IS NULL) AND (decision IS NULL) = (decided_at IS NULL)),
    CHECK (proposal_id IS NULL OR decision = 'real_change'),
    CHECK (statement IS NOT NULL OR locator IS NOT NULL)
);
CREATE INDEX extraction_drops_open ON extraction_drops (organization_id, workspace_id, created_at) WHERE decision IS NULL;
ALTER TABLE extraction_drops ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON extraction_drops
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));

-- Owners turn an unchecked item into a proposal through the governance role, which had no insert path.
CREATE POLICY organization_insert ON extraction_proposals FOR INSERT
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));
