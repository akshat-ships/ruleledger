-- Separate release role has no policy to edit published knowledge or scan receipts.
ALTER TABLE source_resources ENABLE ROW LEVEL SECURITY;
ALTER TABLE revision_payloads ENABLE ROW LEVEL SECURITY;
CREATE POLICY manual_resource_read ON source_resources FOR SELECT
    USING (organization_id=current_setting('ruleledger.organization_id',true) AND id LIKE 'manual:%');
CREATE POLICY manual_resource_lock ON source_resources FOR UPDATE
    USING (organization_id=current_setting('ruleledger.organization_id',true) AND id LIKE 'manual:%') WITH CHECK (false);
CREATE POLICY manual_resource_insert ON source_resources FOR INSERT
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true) AND id LIKE 'manual:%' AND origin_uri=id);
CREATE POLICY manual_payload_read ON revision_payloads FOR SELECT
    USING (organization_id=current_setting('ruleledger.organization_id',true) AND source_id LIKE 'manual:%');
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['source_revisions','workspace_sources','revision_payloads','ingestion_jobs','revision_access_grants'] LOOP
        EXECUTE format('CREATE POLICY manual_release_insert ON %I FOR INSERT WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true) AND source_id LIKE ''manual:%%'')',t);
    END LOOP;
END $$;
