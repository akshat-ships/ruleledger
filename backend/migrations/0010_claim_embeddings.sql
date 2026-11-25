CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE claim_embeddings (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    version_id text NOT NULL,
    model_id text NOT NULL,
    statement_digest text NOT NULL CHECK (statement_digest ~ '^[0-9a-f]{64}$'),
    embedding vector(1024) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (organization_id,workspace_id,version_id,model_id),
    FOREIGN KEY (organization_id,workspace_id,version_id) REFERENCES claim_versions(organization_id,workspace_id,id)
);
CREATE INDEX claim_embeddings_model_scope ON claim_embeddings(organization_id,workspace_id,model_id);
ALTER TABLE claim_embeddings ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_read ON claim_embeddings FOR SELECT
    USING (organization_id=current_setting('ruleledger.organization_id',true));
