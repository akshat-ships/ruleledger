-- Triage of communication units (an e-mail, a chat message, a window of transcript cues) per workspace.
-- Only units labelled decision, proposal or practice are read by extraction; the blocks themselves never change.
CREATE TABLE message_triage (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    source_id text NOT NULL,
    revision_id text NOT NULL,
    unit text NOT NULL,
    locators text[] NOT NULL CHECK (cardinality(locators) BETWEEN 1 AND 5000),
    label text NOT NULL CHECK (label IN ('decision','proposal','practice','discussion','question','noise','spoof')),
    reason text NOT NULL DEFAULT '' CHECK (length(reason) <= 300),
    question text CHECK (question IS NULL OR (label = 'question' AND length(question) BETWEEN 1 AND 500)),
    method text NOT NULL CHECK (method IN ('rule','model','owner')),
    model_id text CHECK ((method = 'model') = (model_id IS NOT NULL)),
    prompt_version text NOT NULL CHECK (length(prompt_version) BETWEEN 1 AND 40),
    decided_by text CHECK ((method = 'owner') = (decided_by IS NOT NULL)),
    decided_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (organization_id, workspace_id, source_id, revision_id, unit),
    FOREIGN KEY (organization_id, workspace_id, source_id) REFERENCES workspace_sources(organization_id, workspace_id, source_id),
    FOREIGN KEY (organization_id, source_id, revision_id, unit) REFERENCES canonical_blocks(organization_id, source_id, revision_id, locator)
);
CREATE INDEX message_triage_questions ON message_triage (organization_id, workspace_id, decided_at) WHERE label = 'question';
ALTER TABLE message_triage ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_read ON message_triage FOR SELECT USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY organization_insert ON message_triage FOR INSERT WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY organization_update ON message_triage FOR UPDATE USING (organization_id=current_setting('ruleledger.organization_id',true)) WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
