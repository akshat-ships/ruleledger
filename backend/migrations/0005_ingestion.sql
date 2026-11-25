-- Synthetic internal ingestion storage. Production originals will move to S3.
CREATE TABLE revision_payloads (
    organization_id text NOT NULL,
    source_id text NOT NULL,
    revision_id text NOT NULL,
    media_type text NOT NULL,
    payload bytea NOT NULL CHECK (octet_length(payload) BETWEEN 1 AND 1048576),
    PRIMARY KEY (organization_id,source_id,revision_id),
    FOREIGN KEY (organization_id,source_id,revision_id) REFERENCES source_revisions(organization_id,source_id,id)
);
CREATE TABLE ingestion_jobs (
    organization_id text NOT NULL,
    source_id text NOT NULL,
    revision_id text NOT NULL,
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','parsed','needs_review','failed')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
    available_at timestamptz NOT NULL DEFAULT now(),
    lease_token text,
    lease_until timestamptz,
    error_code text,
    PRIMARY KEY (organization_id,source_id,revision_id),
    FOREIGN KEY (organization_id,source_id,revision_id) REFERENCES revision_payloads(organization_id,source_id,revision_id),
    CHECK ((status='running') = (lease_token IS NOT NULL AND lease_until IS NOT NULL)),
    CHECK ((lease_token IS NULL) = (lease_until IS NULL))
);
CREATE INDEX ingestion_queue ON ingestion_jobs(organization_id,status,available_at);
CREATE TABLE canonical_blocks (
    organization_id text NOT NULL,
    source_id text NOT NULL,
    revision_id text NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    kind text NOT NULL CHECK (kind IN ('heading','paragraph','list_item')),
    locator text NOT NULL,
    content text NOT NULL,
    PRIMARY KEY (organization_id,source_id,revision_id,ordinal),
    UNIQUE (organization_id,source_id,revision_id,locator),
    FOREIGN KEY (organization_id,source_id,revision_id) REFERENCES revision_payloads(organization_id,source_id,revision_id)
);
