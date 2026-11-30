-- Deployment-owned registration and employee consent metadata. No bearer or refresh tokens.
CREATE TABLE microsoft_broker_registrations (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    request_id text NOT NULL,
    registration_id uuid NOT NULL,
    collection_id text NOT NULL,
    tenant_id uuid NOT NULL,
    identity_issuer text NOT NULL,
    PRIMARY KEY (organization_id,workspace_id,request_id),
    UNIQUE (organization_id,registration_id),
    FOREIGN KEY (organization_id,workspace_id,request_id,collection_id)
        REFERENCES connector_onboarding_requests(organization_id,workspace_id,id,collection_id),
    FOREIGN KEY (organization_id,workspace_id,request_id)
        REFERENCES connector_admin_reviews(organization_id,workspace_id,request_id)
);
CREATE TABLE microsoft_employee_consents (
    organization_id text NOT NULL,
    registration_id uuid NOT NULL,
    subject text NOT NULL,
    object_id uuid NOT NULL,
    credential_ref uuid NOT NULL,
    expires_at timestamptz NOT NULL,
    generation bigint NOT NULL DEFAULT 0,
    revoked_at timestamptz,
    PRIMARY KEY (organization_id,registration_id,subject),
    UNIQUE (organization_id,registration_id,object_id),
    UNIQUE (organization_id,credential_ref),
    FOREIGN KEY (organization_id,registration_id)
        REFERENCES microsoft_broker_registrations(organization_id,registration_id)
);
ALTER TABLE microsoft_broker_registrations ENABLE ROW LEVEL SECURITY;
ALTER TABLE microsoft_employee_consents ENABLE ROW LEVEL SECURITY;
CREATE POLICY broker_scope ON microsoft_broker_registrations
    USING (organization_id=current_setting('ruleledger.organization_id',true))
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY consent_scope ON microsoft_employee_consents
    USING (organization_id=current_setting('ruleledger.organization_id',true))
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
