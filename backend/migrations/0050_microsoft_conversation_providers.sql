-- Microsoft collections beyond OneDrive/SharePoint: a Teams channel, one organizer's meeting transcripts, one shared-mailbox folder.
-- Existing requests stay drive requests; an activation must carry its request's provider.
ALTER TABLE connector_onboarding_requests ADD COLUMN provider text NOT NULL DEFAULT 'microsoft-drive'
    CHECK (provider IN ('microsoft-drive','microsoft-teams-channel','microsoft-teams-transcripts','microsoft-mailbox'));
ALTER TABLE connector_onboarding_requests ADD UNIQUE (organization_id,workspace_id,id,provider,collection_id);
ALTER TABLE connector_activations DROP CONSTRAINT connector_activations_provider_check;
ALTER TABLE connector_activations ADD CONSTRAINT connector_activations_provider_check
    CHECK (provider IN ('microsoft-drive','microsoft-teams-channel','microsoft-teams-transcripts','microsoft-mailbox'));
ALTER TABLE connector_activations ADD CONSTRAINT connector_activations_request_provider
    FOREIGN KEY (organization_id,workspace_id,request_id,provider,collection_id)
    REFERENCES connector_onboarding_requests(organization_id,workspace_id,id,provider,collection_id);
