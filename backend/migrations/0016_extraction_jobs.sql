-- Explicit workspace owner opt-in to automated extraction; no publication authority.
CREATE TABLE extraction_policies (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    owner_id text NOT NULL,
    issuer text NOT NULL,
    subject text NOT NULL,
    model_id text NOT NULL,
    enabled boolean NOT NULL,
    generation bigint NOT NULL CHECK (generation>0),
    PRIMARY KEY (organization_id,workspace_id),
    FOREIGN KEY (organization_id,workspace_id,owner_id) REFERENCES workspace_memberships(organization_id,workspace_id,principal_id)
);
CREATE TABLE extraction_jobs (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    source_id text NOT NULL,
    revision_id text NOT NULL,
    policy_generation bigint NOT NULL,
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','ready','needs_review','failed','superseded')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    lease_token text,
    lease_until timestamptz,
    run_id text,
    PRIMARY KEY (organization_id,workspace_id,source_id,revision_id,policy_generation),
    FOREIGN KEY (organization_id,workspace_id) REFERENCES extraction_policies(organization_id,workspace_id),
    FOREIGN KEY (organization_id,workspace_id,source_id) REFERENCES workspace_sources(organization_id,workspace_id,source_id),
    FOREIGN KEY (organization_id,source_id,revision_id) REFERENCES ingestion_jobs(organization_id,source_id,revision_id),
    FOREIGN KEY (organization_id,workspace_id,run_id) REFERENCES extraction_runs(organization_id,workspace_id,id),
    CHECK ((status='running')=(lease_token IS NOT NULL AND lease_until IS NOT NULL)),
    CHECK ((lease_token IS NULL)=(lease_until IS NULL)),
    CHECK ((status='ready')=(run_id IS NOT NULL))
);
CREATE INDEX extraction_queue ON extraction_jobs(organization_id,status,available_at);
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['extraction_policies','extraction_jobs'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('CREATE POLICY organization_scope ON %I USING (organization_id=current_setting(''ruleledger.organization_id'',true)) WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
    END LOOP;
END $$;
