ALTER TABLE answer_jobs ADD COLUMN created_at timestamptz NOT NULL DEFAULT clock_timestamp();
CREATE INDEX answer_history ON answer_jobs(organization_id,workspace_id,principal_id,issuer,subject,created_at DESC,id DESC);
CREATE INDEX answer_principal_queue ON answer_jobs(organization_id,principal_id,status);
-- A restrictive request identity fence supplements the existing organization policy.
-- Trusted workers have no request identity context; API sets both values on every fresh connection.
CREATE POLICY request_identity_scope ON answer_jobs AS RESTRICTIVE
    USING ((NULLIF(current_setting('ruleledger.request_issuer',true),'') IS NULL AND NULLIF(current_setting('ruleledger.request_subject',true),'') IS NULL)
        OR (issuer=current_setting('ruleledger.request_issuer',true) AND subject=current_setting('ruleledger.request_subject',true)))
    WITH CHECK ((NULLIF(current_setting('ruleledger.request_issuer',true),'') IS NULL AND NULLIF(current_setting('ruleledger.request_subject',true),'') IS NULL)
        OR (issuer=current_setting('ruleledger.request_issuer',true) AND subject=current_setting('ruleledger.request_subject',true)));
