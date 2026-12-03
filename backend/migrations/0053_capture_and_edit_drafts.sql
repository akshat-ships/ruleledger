-- Expert replies and captured know-how are submissions, not knowledge: an owner accepts one into the
-- quarantine upload path (screening, release, triage, extraction, review). Edit drafts propose the
-- change a document still in force needs after a rule changed; nothing is written to the document.
CREATE TABLE knowledge_submissions (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('expert_reply','know_how')),
    job_id text,
    author_id text NOT NULL,
    title text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 200),
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload)='object' AND length(payload::text) <= 100000),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted','rejected')),
    upload_id text,
    decided_by text,
    decided_at timestamptz,
    rationale text CHECK (rationale IS NULL OR length(btrim(rationale)) BETWEEN 1 AND 2000),
    submitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, id),
    UNIQUE (organization_id, workspace_id, kind, job_id),
    CHECK ((kind = 'expert_reply') = (job_id IS NOT NULL)),
    CHECK ((status = 'pending') = (decided_by IS NULL AND decided_at IS NULL AND rationale IS NULL)),
    CHECK ((status = 'accepted') = (upload_id IS NOT NULL)),
    FOREIGN KEY (organization_id, workspace_id, job_id) REFERENCES answer_jobs(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, author_id) REFERENCES principals(organization_id, id),
    FOREIGN KEY (organization_id, decided_by) REFERENCES principals(organization_id, id)
);
CREATE TABLE document_edit_drafts (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    publication_id text NOT NULL,
    source_id text NOT NULL,
    revision_id text NOT NULL,
    locator text NOT NULL,
    original_text text NOT NULL,
    proposed_text text NOT NULL CHECK (length(proposed_text) BETWEEN 1 AND 20000),
    summary text NOT NULL CHECK (length(summary) <= 500),
    problems jsonb NOT NULL CHECK (jsonb_typeof(problems)='array'),
    model_id text NOT NULL,
    prompt_version text NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','applied','dismissed')),
    decided_by text,
    decided_at timestamptz,
    rationale text CHECK (rationale IS NULL OR length(btrim(rationale)) BETWEEN 1 AND 2000),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, publication_id, source_id, revision_id, locator),
    CHECK ((status = 'pending') = (decided_by IS NULL AND decided_at IS NULL AND rationale IS NULL)),
    FOREIGN KEY (organization_id, workspace_id, publication_id) REFERENCES publications(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, source_id, revision_id, locator) REFERENCES canonical_blocks(organization_id, source_id, revision_id, locator)
);
CREATE TABLE edit_draft_scans (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    publication_id text NOT NULL,
    drafts integer NOT NULL CHECK (drafts >= 0),
    scanned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, publication_id),
    FOREIGN KEY (organization_id, workspace_id, publication_id) REFERENCES publications(organization_id, workspace_id, id)
);
DO $$DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['knowledge_submissions','document_edit_drafts','edit_draft_scans'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY organization_read ON %I FOR SELECT USING (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
    EXECUTE format('CREATE POLICY organization_insert ON %I FOR INSERT WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
    EXECUTE format('CREATE POLICY organization_update ON %I FOR UPDATE USING (organization_id=current_setting(''ruleledger.organization_id'',true)) WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
  END LOOP;
END$$;
