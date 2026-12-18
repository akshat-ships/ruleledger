-- Retention per source (M55). An administrator can say, for one connection or forwarding address, that what came in
-- through it and never became part of a rule is removed after N days: chatter, notices, threads that changed nothing.
-- Anything that is evidence for a rule (current or past), part of a proposed change, or a possible rule still waiting
-- for the owner is always kept. Removal uses the same erasure as purging a source and leaves the same tombstone.
CREATE TABLE source_retention_rules (
    organization_id text NOT NULL REFERENCES organizations(id),
    kind text NOT NULL CHECK (kind IN ('connection','forwarding_address')),
    target_id text NOT NULL CHECK (length(target_id) BETWEEN 1 AND 200),
    unused_days integer CHECK (unused_days IS NULL OR unused_days BETWEEN 30 AND 3650),  -- NULL: keep everything
    set_by text NOT NULL,
    set_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, kind, target_id),
    FOREIGN KEY (organization_id, set_by) REFERENCES principals(organization_id, id)
);
ALTER TABLE source_retention_rules ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON source_retention_rules
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));
