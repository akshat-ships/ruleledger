-- Approval by the size of a change (M48, ADR-120). A chain says which kinds of change it applies to; each change
-- records, once, which kind it is and what that meant for its chain, so the final reviewer and an audit can see why.
--   new: the rule has no current version; change: its meaning changes; wording: an owner declared that only the
--   wording changes (refused if the kind, the typed value or the end date differs); retirement: it ends a rule.
ALTER TABLE approval_chains ADD COLUMN applies_to text[] NOT NULL DEFAULT ARRAY['new','change','wording','retirement']
    CHECK (cardinality(applies_to) BETWEEN 1 AND 4 AND applies_to <@ ARRAY['new','change','wording','retirement']);
CREATE TABLE candidate_routing (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    candidate_id text NOT NULL,
    change_size text NOT NULL CHECK (change_size IN ('new','change','wording','retirement')),
    declared_by text,  -- who said only the wording changes
    chain_id text,  -- the current chain for the change's risk, if any
    routed text NOT NULL CHECK (routed IN ('chain','not_applicable','no_chain')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, candidate_id),
    FOREIGN KEY (organization_id, workspace_id, candidate_id) REFERENCES candidates(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id, chain_id) REFERENCES approval_chains(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, declared_by) REFERENCES principals(organization_id, id),
    CHECK ((change_size = 'wording') = (declared_by IS NOT NULL)),
    CHECK ((routed = 'no_chain') = (chain_id IS NULL))
);
ALTER TABLE candidate_routing ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_read ON candidate_routing FOR SELECT USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY organization_insert ON candidate_routing FOR INSERT WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
