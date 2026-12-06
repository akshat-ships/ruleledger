-- Shared mailboxes and SharePoint libraries for whole teams (M24). Instead of a consent broker for up to five
-- people, the approving administrator names the Entra group whose members read the collection; the app reads the
-- group's current members with its own token and those members are the audience. Recorded per activation.
ALTER TABLE connector_activations ADD COLUMN readers_group_id uuid,
    ADD COLUMN readers_group_name text CHECK (readers_group_name IS NULL OR length(readers_group_name) BETWEEN 1 AND 256),
    ADD CONSTRAINT connector_activations_group_name CHECK ((readers_group_id IS NULL) = (readers_group_name IS NULL));
ALTER TABLE connector_activations DROP CONSTRAINT connector_activations_provider_binding;
ALTER TABLE connector_activations ADD CONSTRAINT connector_activations_provider_binding CHECK (
    CASE WHEN provider = 'slack-channel' THEN slack_team_id IS NOT NULL AND tenant_id IS NULL AND broker_registration_id IS NULL
            AND readers_group_id IS NULL
         WHEN provider = 'microsoft-teams-channel' THEN slack_team_id IS NULL AND tenant_id IS NOT NULL AND readers_group_id IS NULL
         WHEN provider IN ('microsoft-mailbox', 'microsoft-drive') THEN slack_team_id IS NULL AND tenant_id IS NOT NULL
            AND ((broker_registration_id IS NOT NULL AND readers_group_id IS NULL) OR (broker_registration_id IS NULL AND readers_group_id IS NOT NULL))
         ELSE slack_team_id IS NULL AND tenant_id IS NOT NULL AND broker_registration_id IS NOT NULL AND readers_group_id IS NULL END);
