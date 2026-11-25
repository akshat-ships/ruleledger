-- Initial schema; apply to an empty Ruleledger database, never the legacy database.
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE organizations (
    id text PRIMARY KEY CHECK (length(btrim(id)) > 0),
    name text NOT NULL CHECK (length(btrim(name)) > 0)
);
CREATE TABLE workspaces (
    organization_id text NOT NULL REFERENCES organizations(id),
    id text NOT NULL,
    name text NOT NULL,
    PRIMARY KEY (organization_id, id)
);
CREATE TABLE principals (
    organization_id text NOT NULL REFERENCES organizations(id),
    id text NOT NULL,
    active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (organization_id, id)
);
CREATE TABLE workspace_memberships (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    principal_id text NOT NULL,
    role text NOT NULL CHECK (role IN ('employee', 'owner', 'reviewer')),
    active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (organization_id, workspace_id, principal_id),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id)
);
CREATE TABLE source_resources (
    organization_id text NOT NULL REFERENCES organizations(id),
    id text NOT NULL,
    origin_uri text NOT NULL,
    PRIMARY KEY (organization_id, id)
);
CREATE TABLE source_revisions (
    organization_id text NOT NULL,
    source_id text NOT NULL,
    id text NOT NULL,
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    received_at timestamptz NOT NULL,
    PRIMARY KEY (organization_id, source_id, id),
    FOREIGN KEY (organization_id, source_id) REFERENCES source_resources(organization_id, id)
);
-- Assignment is business ownership/applicability, not a document ACL.
CREATE TABLE workspace_sources (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    source_id text NOT NULL,
    PRIMARY KEY (organization_id, workspace_id, source_id),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id),
    FOREIGN KEY (organization_id, source_id) REFERENCES source_resources(organization_id, id)
);
CREATE TABLE claims (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    applicability jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(applicability) = 'object'),
    PRIMARY KEY (organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id)
);
CREATE TABLE candidates (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    claim_id text NOT NULL,
    statement text NOT NULL CHECK (length(btrim(statement)) > 0),
    valid_from timestamptz NOT NULL,
    valid_to timestamptz,
    submitted_by text NOT NULL,
    submitted_at timestamptz NOT NULL,
    CHECK (valid_to IS NULL OR valid_to > valid_from),
    PRIMARY KEY (organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id, claim_id) REFERENCES claims(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, submitted_by) REFERENCES principals(organization_id, id)
);
CREATE TABLE candidate_evidence (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    candidate_id text NOT NULL,
    source_id text NOT NULL,
    revision_id text NOT NULL,
    locator text NOT NULL CHECK (length(btrim(locator)) > 0),
    PRIMARY KEY (organization_id, workspace_id, candidate_id, source_id, revision_id, locator),
    FOREIGN KEY (organization_id, workspace_id, candidate_id) REFERENCES candidates(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id, source_id) REFERENCES workspace_sources(organization_id, workspace_id, source_id),
    FOREIGN KEY (organization_id, source_id, revision_id) REFERENCES source_revisions(organization_id, source_id, id)
);
CREATE TABLE publications (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    candidate_id text NOT NULL,
    approved_by text NOT NULL,
    recorded_at timestamptz NOT NULL,
    PRIMARY KEY (organization_id, workspace_id, id),
    UNIQUE (organization_id, workspace_id, candidate_id),
    FOREIGN KEY (organization_id, workspace_id, candidate_id) REFERENCES candidates(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, approved_by) REFERENCES principals(organization_id, id)
);
CREATE TABLE claim_versions (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    claim_id text NOT NULL,
    publication_id text NOT NULL,
    statement text NOT NULL,
    valid_from timestamptz NOT NULL,
    valid_to timestamptz,
    recorded_at timestamptz NOT NULL,
    retracted_at timestamptz,
    CHECK (valid_to IS NULL OR valid_to > valid_from),
    CHECK (retracted_at IS NULL OR retracted_at > recorded_at),
    PRIMARY KEY (organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id, claim_id) REFERENCES claims(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id, publication_id) REFERENCES publications(organization_id, workspace_id, id),
    -- One belief at any pair of business and transaction instants, per stable claim.
    EXCLUDE USING gist (
        organization_id WITH =, workspace_id WITH =, claim_id WITH =,
        tstzrange(valid_from, valid_to, '[)') WITH &&,
        tstzrange(recorded_at, retracted_at, '[)') WITH &&
    )
);
CREATE TABLE version_evidence (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    version_id text NOT NULL,
    source_id text NOT NULL,
    revision_id text NOT NULL,
    locator text NOT NULL,
    PRIMARY KEY (organization_id, workspace_id, version_id, source_id, revision_id, locator),
    FOREIGN KEY (organization_id, workspace_id, version_id) REFERENCES claim_versions(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, source_id, revision_id) REFERENCES source_revisions(organization_id, source_id, id)
);
