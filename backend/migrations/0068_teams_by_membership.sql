-- Teams channels by membership (M17). A Teams channel may be activated without a consent broker: the Teams app
-- reads its messages and members with its own resource-specific consent, and the channel's members (in the
-- connection's tenant) are its audience. Every other Microsoft collection still needs a broker registration
-- (delegated proof per consenting person); Slack stays as it was.
ALTER TABLE connector_activations DROP CONSTRAINT connector_activations_provider_binding;
ALTER TABLE connector_activations ADD CONSTRAINT connector_activations_provider_binding CHECK (
    CASE WHEN provider = 'slack-channel' THEN slack_team_id IS NOT NULL AND tenant_id IS NULL AND broker_registration_id IS NULL
         WHEN provider = 'microsoft-teams-channel' THEN slack_team_id IS NULL AND tenant_id IS NOT NULL
         ELSE slack_team_id IS NULL AND tenant_id IS NOT NULL AND broker_registration_id IS NOT NULL END);
