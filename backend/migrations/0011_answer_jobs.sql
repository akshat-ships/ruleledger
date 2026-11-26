-- Internal worker queue; never grant direct job-table access to employees.
CREATE TABLE answer_jobs (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    principal_id text NOT NULL,
    issuer text NOT NULL,
    subject text NOT NULL,
    request_key text NOT NULL,
    question text NOT NULL CHECK (length(btrim(question)) BETWEEN 1 AND 1000),
    valid_at timestamptz NOT NULL,
    known_at timestamptz NOT NULL,
    context jsonb NOT NULL CHECK (jsonb_typeof(context)='object'),
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','answered','needs_review','failed')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
    available_at timestamptz NOT NULL DEFAULT now(),
    lease_token text,
    lease_until timestamptz,
    result jsonb,
    manifest jsonb,
    PRIMARY KEY (organization_id,id),
    UNIQUE (organization_id,workspace_id,principal_id,issuer,subject,request_key),
    FOREIGN KEY (organization_id,workspace_id) REFERENCES workspaces(organization_id,id),
    FOREIGN KEY (organization_id,principal_id) REFERENCES principals(organization_id,id),
    CHECK ((status='running')=(lease_token IS NOT NULL AND lease_until IS NOT NULL)),
    CHECK ((lease_token IS NULL)=(lease_until IS NULL)),
    CHECK ((status='answered')=(result IS NOT NULL AND manifest IS NOT NULL)),
    CHECK ((result IS NULL)=(manifest IS NULL))
);
CREATE INDEX answer_queue ON answer_jobs(organization_id,status,available_at);
ALTER TABLE answer_jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON answer_jobs USING (organization_id=current_setting('ruleledger.organization_id',true))
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
