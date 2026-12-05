-- Slack channels as a connector (M13). An activation of a Slack channel has no Microsoft tenant or consent broker:
-- the Slack app's bot token is the deployment's, and the activation records the workspace it was verified against.
ALTER TABLE connector_onboarding_requests DROP CONSTRAINT connector_onboarding_requests_provider_check;
ALTER TABLE connector_onboarding_requests ADD CONSTRAINT connector_onboarding_requests_provider_check
    CHECK (provider IN ('microsoft-drive','microsoft-teams-channel','microsoft-teams-transcripts','microsoft-mailbox','slack-channel'));
ALTER TABLE connector_activations DROP CONSTRAINT connector_activations_provider_check;
ALTER TABLE connector_activations ADD CONSTRAINT connector_activations_provider_check
    CHECK (provider IN ('microsoft-drive','microsoft-teams-channel','microsoft-teams-transcripts','microsoft-mailbox','slack-channel'));
ALTER TABLE connector_activations ALTER COLUMN tenant_id DROP NOT NULL;
ALTER TABLE connector_activations ALTER COLUMN broker_registration_id DROP NOT NULL;
ALTER TABLE connector_activations ADD COLUMN slack_team_id text CHECK (slack_team_id ~ '^[TE][A-Z0-9]{2,20}$');
ALTER TABLE connector_activations ADD CONSTRAINT connector_activations_provider_binding CHECK (
    CASE WHEN provider = 'slack-channel' THEN slack_team_id IS NOT NULL AND tenant_id IS NULL AND broker_registration_id IS NULL
         ELSE slack_team_id IS NULL AND tenant_id IS NOT NULL AND broker_registration_id IS NOT NULL END);
