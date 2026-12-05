-- Change cases (M10b): one change, many mentions. The same change said in a call, a chat and an email becomes
-- one case with all its evidence; a mention with a different value is kept in the case as a contradiction for
-- the approver to see. Cases also carry the first-mention time that the lead-time clock starts from.
CREATE TABLE change_cases (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    subject text NOT NULL CHECK (length(subject) BETWEEN 1 AND 120),
    scope jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(scope) = 'object'),
    value jsonb CHECK (value IS NULL OR jsonb_typeof(value) = 'object'),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'staged')),
    candidate_id text,
    first_mention_at timestamptz NOT NULL,
    last_mention_at timestamptz NOT NULL,
    opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    staged_at timestamptz,
    PRIMARY KEY (organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id),
    FOREIGN KEY (organization_id, workspace_id, candidate_id) REFERENCES candidates(organization_id, workspace_id, id),
    CHECK ((status = 'staged') = (candidate_id IS NOT NULL) AND (status = 'staged') = (staged_at IS NOT NULL)),
    CHECK (first_mention_at <= last_mention_at)
);
CREATE INDEX change_cases_open ON change_cases (organization_id, workspace_id, last_mention_at) WHERE status = 'open';
ALTER TABLE change_cases ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON change_cases
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));

ALTER TABLE extraction_proposals ADD COLUMN case_id text;
ALTER TABLE extraction_proposals ADD COLUMN case_relation text
    CHECK (case_relation IS NULL OR case_relation IN ('first', 'supports', 'restates', 'contradicts'));
ALTER TABLE extraction_proposals ADD CONSTRAINT extraction_proposals_case
    FOREIGN KEY (organization_id, workspace_id, case_id) REFERENCES change_cases(organization_id, workspace_id, id);
ALTER TABLE extraction_proposals ADD CONSTRAINT extraction_proposals_case_relation
    CHECK ((case_id IS NULL) = (case_relation IS NULL));
CREATE INDEX extraction_proposals_by_case ON extraction_proposals (organization_id, workspace_id, case_id) WHERE case_id IS NOT NULL;
