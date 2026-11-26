CREATE TABLE knowledge_topics (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    label text NOT NULL,
    normalized_label text NOT NULL,
    approved_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (organization_id,workspace_id,id),
    UNIQUE (organization_id,workspace_id,normalized_label),
    FOREIGN KEY (organization_id,workspace_id) REFERENCES workspaces(organization_id,id),
    FOREIGN KEY (organization_id,approved_by) REFERENCES principals(organization_id,id)
);
CREATE TABLE claim_catalog (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    claim_id text NOT NULL,
    topic_id text NOT NULL,
    label text NOT NULL,
    normalized_label text NOT NULL,
    scope_key text NOT NULL,
    approved_by text NOT NULL,
    PRIMARY KEY (organization_id,workspace_id,claim_id),
    UNIQUE (organization_id,workspace_id,topic_id,normalized_label,scope_key),
    FOREIGN KEY (organization_id,workspace_id,claim_id) REFERENCES claims(organization_id,workspace_id,id),
    FOREIGN KEY (organization_id,workspace_id,topic_id) REFERENCES knowledge_topics(organization_id,workspace_id,id),
    FOREIGN KEY (organization_id,approved_by) REFERENCES principals(organization_id,id)
);
CREATE TABLE source_authority (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    source_id text NOT NULL,
    rank integer NOT NULL CHECK (rank BETWEEN 0 AND 100),
    rationale text NOT NULL CHECK (length(btrim(rationale))>0),
    approved_by text NOT NULL,
    approved_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (organization_id,workspace_id,source_id),
    FOREIGN KEY (organization_id,workspace_id,source_id) REFERENCES workspace_sources(organization_id,workspace_id,source_id),
    FOREIGN KEY (organization_id,approved_by) REFERENCES principals(organization_id,id)
);
