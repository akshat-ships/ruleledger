-- Meetings Ruleledger was added to (M45, ADR-118). A linked member adds the app to one Teams meeting; with that
-- meeting's own consent (resource-specific, granted at install) the worker reads its transcript after it ends and
-- files it as a submission the process owner takes in or not, like a message sent from Teams. Nothing is read from a
-- meeting it was not added to, and attendees are told in the meeting chat when it is added.
CREATE TABLE teams_meetings (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    chat_id text NOT NULL CHECK (length(chat_id) BETWEEN 1 AND 300),
    meeting_id text NOT NULL CHECK (length(meeting_id) BETWEEN 1 AND 500),
    service_url text NOT NULL CHECK (length(service_url) BETWEEN 1 AND 300),
    installed_by text NOT NULL,
    installed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL DEFAULT 'installed' CHECK (status IN ('installed', 'ended', 'captured', 'no_transcript', 'failed', 'removed')),
    title text CHECK (title IS NULL OR length(title) <= 200),
    ended_at timestamptz,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 100),
    next_try_at timestamptz,
    submission_id text,
    PRIMARY KEY (organization_id, chat_id),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id),
    FOREIGN KEY (organization_id, installed_by) REFERENCES principals(organization_id, id),
    CHECK ((status = 'captured') = (submission_id IS NOT NULL))
);
CREATE INDEX teams_meetings_due ON teams_meetings (organization_id, next_try_at) WHERE status = 'ended';
ALTER TABLE teams_meetings ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON teams_meetings
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));

-- A transcript is a submission too. It keeps the WebVTT text (taken in as text/vtt, so the product's transcript parser
-- reads its cues), which can be longer than a chat message: up to 2 MB of JSON for transcripts, 100 kB otherwise.
ALTER TABLE knowledge_submissions DROP CONSTRAINT knowledge_submissions_kind_check;
ALTER TABLE knowledge_submissions ADD CONSTRAINT knowledge_submissions_kind_check
    CHECK (kind IN ('expert_reply', 'know_how', 'forwarded_message', 'meeting_transcript'));
ALTER TABLE knowledge_submissions DROP CONSTRAINT knowledge_submissions_payload_check;
ALTER TABLE knowledge_submissions ADD CONSTRAINT knowledge_submissions_payload_check
    CHECK (jsonb_typeof(payload) = 'object'
           AND length(payload::text) <= CASE WHEN kind = 'meeting_transcript' THEN 2000000 ELSE 100000 END);
