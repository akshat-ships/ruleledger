CREATE TABLE screening_jobs (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    upload_id text NOT NULL,
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','clean','blocked','failed','cancelled')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    lease_token text,
    lease_until timestamptz,
    PRIMARY KEY (organization_id,workspace_id,upload_id),
    FOREIGN KEY (organization_id,workspace_id,upload_id) REFERENCES quarantined_uploads(organization_id,workspace_id,id),
    CHECK ((status='running')=(lease_token IS NOT NULL AND lease_until IS NOT NULL)),
    CHECK ((lease_token IS NULL)=(lease_until IS NULL))
);
INSERT INTO screening_jobs (organization_id,workspace_id,upload_id)
SELECT organization_id,workspace_id,id FROM quarantined_uploads WHERE status='quarantined';
ALTER TABLE screening_jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY screening_job_read ON screening_jobs FOR SELECT USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY screening_job_insert ON screening_jobs FOR INSERT WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY screening_job_update ON screening_jobs FOR UPDATE USING (organization_id=current_setting('ruleledger.organization_id',true))
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
CREATE INDEX screening_queue ON screening_jobs(organization_id,status,available_at,lease_until);
