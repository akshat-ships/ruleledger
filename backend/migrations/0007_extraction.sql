-- AI outputs stay separate from approved claims/candidates until human mapping.
CREATE TABLE extraction_runs (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    source_id text NOT NULL,
    revision_id text NOT NULL,
    id text NOT NULL,
    model_id text NOT NULL,
    prompt_version text NOT NULL,
    input_digest text NOT NULL CHECK (input_digest ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (organization_id,workspace_id,id),
    UNIQUE (organization_id,workspace_id,source_id,revision_id,model_id,prompt_version,input_digest),
    FOREIGN KEY (organization_id,workspace_id,source_id) REFERENCES workspace_sources(organization_id,workspace_id,source_id),
    FOREIGN KEY (organization_id,source_id,revision_id) REFERENCES revision_payloads(organization_id,source_id,revision_id)
);
CREATE TABLE extraction_proposals (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    run_id text NOT NULL,
    source_id text NOT NULL,
    revision_id text NOT NULL,
    locator text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('rule','procedure','definition','practice','proposed_change')),
    statement text NOT NULL,
    quote text NOT NULL,
    effective_date_hint date,
    candidate_id text,
    PRIMARY KEY (organization_id,workspace_id,id),
    UNIQUE (organization_id,workspace_id,candidate_id),
    FOREIGN KEY (organization_id,workspace_id,run_id) REFERENCES extraction_runs(organization_id,workspace_id,id),
    FOREIGN KEY (organization_id,source_id,revision_id,locator) REFERENCES canonical_blocks(organization_id,source_id,revision_id,locator),
    FOREIGN KEY (organization_id,workspace_id,candidate_id) REFERENCES candidates(organization_id,workspace_id,id)
);
