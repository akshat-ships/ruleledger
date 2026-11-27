-- Owner inventory reads metadata only; application additionally checks workspace and revision ACL.
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['workspace_sources','source_revisions','ingestion_jobs'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('CREATE POLICY inventory_organization_read ON %I FOR SELECT USING (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
    END LOOP;
END $$;
CREATE INDEX source_inventory_received ON source_revisions(organization_id,received_at DESC,source_id,id);
