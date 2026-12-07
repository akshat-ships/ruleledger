-- Google Workspace connectors (M25): a shared drive and one Gmail label of a shared account. Read with the
-- deployment's service account; the audience is a Google group named by an organization administrator, recorded
-- with the Workspace domain it was verified in.
ALTER TABLE connector_onboarding_requests DROP CONSTRAINT connector_onboarding_requests_provider_check;
ALTER TABLE connector_onboarding_requests ADD CONSTRAINT connector_onboarding_requests_provider_check
    CHECK (provider IN ('microsoft-drive','microsoft-teams-channel','microsoft-teams-transcripts','microsoft-mailbox','slack-channel',
                        'google-drive','gmail-label'));
ALTER TABLE connector_activations DROP CONSTRAINT connector_activations_provider_check;
ALTER TABLE connector_activations ADD CONSTRAINT connector_activations_provider_check
    CHECK (provider IN ('microsoft-drive','microsoft-teams-channel','microsoft-teams-transcripts','microsoft-mailbox','slack-channel',
                        'google-drive','gmail-label'));
ALTER TABLE connector_activations ADD COLUMN google_domain text CHECK (google_domain ~ '^([a-z0-9-]{1,63}\.)+[a-z]{2,24}$'),
    ADD COLUMN readers_group_email text CHECK (readers_group_email ~ '^[a-z0-9._%+-]{1,64}@([a-z0-9-]{1,63}\.)+[a-z]{2,24}$'
        AND split_part(readers_group_email,'@',2) = google_domain);
ALTER TABLE connector_activations DROP CONSTRAINT connector_activations_group_name;
ALTER TABLE connector_activations ADD CONSTRAINT connector_activations_group_name
    CHECK ((readers_group_id IS NULL AND readers_group_email IS NULL) = (readers_group_name IS NULL));
ALTER TABLE connector_activations DROP CONSTRAINT connector_activations_provider_binding;
ALTER TABLE connector_activations ADD CONSTRAINT connector_activations_provider_binding CHECK (
    CASE WHEN provider = 'slack-channel' THEN slack_team_id IS NOT NULL AND tenant_id IS NULL AND broker_registration_id IS NULL
            AND readers_group_id IS NULL AND google_domain IS NULL
         WHEN provider IN ('google-drive', 'gmail-label') THEN google_domain IS NOT NULL AND readers_group_email IS NOT NULL
            AND slack_team_id IS NULL AND tenant_id IS NULL AND broker_registration_id IS NULL AND readers_group_id IS NULL
         WHEN provider = 'microsoft-teams-channel' THEN slack_team_id IS NULL AND tenant_id IS NOT NULL AND readers_group_id IS NULL
            AND google_domain IS NULL
         WHEN provider IN ('microsoft-mailbox', 'microsoft-drive') THEN slack_team_id IS NULL AND tenant_id IS NOT NULL AND google_domain IS NULL
            AND ((broker_registration_id IS NOT NULL AND readers_group_id IS NULL) OR (broker_registration_id IS NULL AND readers_group_id IS NOT NULL))
         ELSE slack_team_id IS NULL AND tenant_id IS NOT NULL AND broker_registration_id IS NOT NULL AND readers_group_id IS NULL
            AND google_domain IS NULL END);
