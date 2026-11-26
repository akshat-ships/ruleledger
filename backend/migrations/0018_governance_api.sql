-- Organization fences for owner/reviewer application services. No role grants here.
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['candidates','candidate_evidence','publications','canonical_blocks','extraction_proposals',
        'knowledge_topics','claim_catalog','source_authority'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('CREATE POLICY organization_read ON %I FOR SELECT USING (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
    END LOOP;
    FOREACH t IN ARRAY ARRAY['candidates','candidate_evidence','publications','claim_versions','version_evidence','claims','knowledge_topics','claim_catalog'] LOOP
        EXECUTE format('CREATE POLICY organization_insert ON %I FOR INSERT WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
    END LOOP;
    -- SELECT FOR UPDATE/SHARE needs a row-lock policy. No actual updates to these rows.
    FOREACH t IN ARRAY ARRAY['identity_bindings','principals','workspace_memberships','revision_access_grants','claims','candidates','candidate_evidence','version_evidence','canonical_blocks','knowledge_topics'] LOOP
        EXECUTE format('CREATE POLICY organization_lock ON %I FOR UPDATE USING (organization_id=current_setting(''ruleledger.organization_id'',true)) WITH CHECK (false)',t);
    END LOOP;
    FOREACH t IN ARRAY ARRAY['claim_versions','extraction_proposals'] LOOP
        EXECUTE format('CREATE POLICY organization_update ON %I FOR UPDATE USING (organization_id=current_setting(''ruleledger.organization_id'',true)) WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
    END LOOP;
END $$;
