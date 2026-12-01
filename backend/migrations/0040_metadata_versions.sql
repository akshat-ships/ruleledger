-- Document metadata inferred at parse time (with the locator it came from), and owner-reviewed
-- supersession proposals between sources. Nothing here changes authority until an owner decides.
CREATE TABLE revision_metadata (
    organization_id text NOT NULL,
    source_id text NOT NULL,
    revision_id text NOT NULL,
    field text NOT NULL CHECK (field IN ('title','version','ref','effective','doc_date','valid_until','owner',
        'status_hint','supersedes','scope','doc_type')),
    value text NOT NULL CHECK (length(btrim(value)) BETWEEN 1 AND 300),
    locator text NOT NULL CHECK (length(btrim(locator)) > 0),
    confidence numeric(4,3) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    PRIMARY KEY (organization_id, source_id, revision_id, field),
    FOREIGN KEY (organization_id, source_id, revision_id) REFERENCES source_revisions(organization_id, source_id, id)
);
CREATE TABLE source_version_proposals (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    newer_source_id text NOT NULL,
    newer_revision_id text NOT NULL,
    older_source_id text NOT NULL,
    older_revision_id text NOT NULL,
    basis text NOT NULL CHECK (basis IN ('reference','title')),
    reason text NOT NULL CHECK (length(btrim(reason)) > 0),
    effective_from date,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted','rejected')),
    proposed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    decided_by text,
    decided_at timestamptz,
    rationale text,
    PRIMARY KEY (organization_id, workspace_id, id),
    UNIQUE (organization_id, workspace_id, newer_source_id, newer_revision_id, older_source_id, older_revision_id),
    CHECK (newer_source_id <> older_source_id),
    CHECK ((status = 'pending') = (decided_by IS NULL)),
    CHECK ((decided_by IS NULL) = (decided_at IS NULL) AND (decided_by IS NULL) = (rationale IS NULL)),
    FOREIGN KEY (organization_id, workspace_id, newer_source_id) REFERENCES workspace_sources(organization_id, workspace_id, source_id),
    FOREIGN KEY (organization_id, workspace_id, older_source_id) REFERENCES workspace_sources(organization_id, workspace_id, source_id),
    FOREIGN KEY (organization_id, newer_source_id, newer_revision_id) REFERENCES source_revisions(organization_id, source_id, id),
    FOREIGN KEY (organization_id, older_source_id, older_revision_id) REFERENCES source_revisions(organization_id, source_id, id),
    FOREIGN KEY (organization_id, decided_by) REFERENCES principals(organization_id, id)
);
CREATE INDEX source_version_proposals_pending ON source_version_proposals (organization_id, workspace_id, status, proposed_at);
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['revision_metadata','source_version_proposals'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('CREATE POLICY organization_read ON %I FOR SELECT USING (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
        EXECUTE format('CREATE POLICY organization_insert ON %I FOR INSERT WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
    END LOOP;
    EXECUTE 'CREATE POLICY organization_update ON source_version_proposals FOR UPDATE USING (organization_id=current_setting(''ruleledger.organization_id'',true)) WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))';
END $$;
-- Owner services write source authority (ranks, and supersession on an accepted proposal).
CREATE POLICY organization_insert ON source_authority FOR INSERT
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY organization_update ON source_authority FOR UPDATE
    USING (organization_id=current_setting('ruleledger.organization_id',true))
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
