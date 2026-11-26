-- Organization fence for the read-only API role. The table owner remains a
-- trusted migration/admin identity; never use that identity for serving requests.
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['claim_versions','claims','identity_bindings','principals',
        'workspace_memberships','version_evidence','revision_access_grants'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY organization_read ON %I FOR SELECT USING (organization_id = current_setting(''ruleledger.organization_id'', true))', t);
    END LOOP;
END $$;
