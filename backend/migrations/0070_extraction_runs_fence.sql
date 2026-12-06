-- extraction_runs was the only tenant table without row-level security (found in the December review). It holds
-- only identifiers, model names and digests, but every other table relies on the organization fence, so this one
-- does too. Roles already set ruleledger.organization_id before touching it.
ALTER TABLE extraction_runs ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON extraction_runs
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));
