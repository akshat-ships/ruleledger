-- Teams bot reply targets and answer feedback (M7e).
-- Both rows belong to the person who asked: the same organization fence and restrictive request-identity
-- fence as answer_jobs, so the answer API role can only see and write its own caller's rows.

CREATE TABLE teams_replies (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    job_id text NOT NULL,
    issuer text NOT NULL,
    subject text NOT NULL,
    service_url text NOT NULL CHECK (service_url ~ '^https://[a-z0-9.-]+/' AND length(service_url) <= 300),
    conversation_id text NOT NULL CHECK (length(conversation_id) BETWEEN 1 AND 400),
    reply_to_id text CHECK (reply_to_id IS NULL OR length(reply_to_id) BETWEEN 1 AND 200),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent','failed','expired')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    settled_at timestamptz,
    PRIMARY KEY (organization_id,job_id),
    FOREIGN KEY (organization_id,job_id) REFERENCES answer_jobs(organization_id,id),
    CHECK ((status='pending')=(settled_at IS NULL))
);
CREATE INDEX teams_reply_queue ON teams_replies(organization_id,status,available_at);

CREATE TABLE answer_feedback (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    job_id text NOT NULL,
    issuer text NOT NULL,
    subject text NOT NULL,
    helpful boolean NOT NULL,
    channel text NOT NULL CHECK (channel IN ('web','teams','agent')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id,job_id),
    FOREIGN KEY (organization_id,job_id) REFERENCES answer_jobs(organization_id,id)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['teams_replies','answer_feedback'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY organization_scope ON %I USING (organization_id=current_setting(''ruleledger.organization_id'',true))
            WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
        EXECUTE format('CREATE POLICY request_identity_scope ON %I AS RESTRICTIVE
            USING ((NULLIF(current_setting(''ruleledger.request_issuer'',true),'''') IS NULL AND NULLIF(current_setting(''ruleledger.request_subject'',true),'''') IS NULL)
                OR (issuer=current_setting(''ruleledger.request_issuer'',true) AND subject=current_setting(''ruleledger.request_subject'',true)))
            WITH CHECK ((NULLIF(current_setting(''ruleledger.request_issuer'',true),'''') IS NULL AND NULLIF(current_setting(''ruleledger.request_subject'',true),'''') IS NULL)
                OR (issuer=current_setting(''ruleledger.request_issuer'',true) AND subject=current_setting(''ruleledger.request_subject'',true)))', t);
    END LOOP;
END $$;
