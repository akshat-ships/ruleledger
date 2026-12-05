-- Teams in team scope (M10e).
-- 1. A channel message the bot sees (resource-specific consent, ChannelMessage.Read.Group) is only a signal: the
--    connector fetches the thread through Graph with its usual access proof, sooner. The bot stores no message text.
-- 2. Where a person's one-to-one chat with the bot is, so approval cards can be sent to them; the same per-person
--    fence as teams_replies.
ALTER TABLE connector_resources ADD COLUMN refresh_requested_at timestamptz;
CREATE INDEX connector_resources_requested ON connector_resources (organization_id, connection_id, refresh_requested_at)
    WHERE refresh_requested_at IS NOT NULL;

CREATE TABLE teams_conversations (
    organization_id text NOT NULL,
    issuer text NOT NULL,
    subject text NOT NULL,
    service_url text NOT NULL CHECK (service_url ~ '^https://[a-z0-9.-]+/' AND length(service_url) <= 300),
    conversation_id text NOT NULL CHECK (length(conversation_id) BETWEEN 1 AND 400),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, issuer, subject)
);
ALTER TABLE teams_conversations ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON teams_conversations USING (organization_id=current_setting('ruleledger.organization_id',true))
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY request_identity_scope ON teams_conversations AS RESTRICTIVE
    USING ((NULLIF(current_setting('ruleledger.request_issuer',true),'') IS NULL AND NULLIF(current_setting('ruleledger.request_subject',true),'') IS NULL)
        OR (issuer=current_setting('ruleledger.request_issuer',true) AND subject=current_setting('ruleledger.request_subject',true)))
    WITH CHECK ((NULLIF(current_setting('ruleledger.request_issuer',true),'') IS NULL AND NULLIF(current_setting('ruleledger.request_subject',true),'') IS NULL)
        OR (issuer=current_setting('ruleledger.request_issuer',true) AND subject=current_setting('ruleledger.request_subject',true)));
