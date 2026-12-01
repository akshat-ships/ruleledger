-- Only hashed state and an opaque encrypted-state reference are persisted.
CREATE TABLE microsoft_consent_sessions (
    organization_id text NOT NULL,
    registration_id uuid NOT NULL,
    session_id uuid NOT NULL,
    subject text NOT NULL,
    principal_id text NOT NULL,
    object_id uuid NOT NULL,
    state_digest text NOT NULL CHECK (state_digest ~ '^[0-9a-f]{64}$'),
    flow_ref uuid NOT NULL,
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz,
    PRIMARY KEY (organization_id,registration_id,session_id),
    UNIQUE (organization_id,registration_id,state_digest),
    UNIQUE (organization_id,flow_ref),
    FOREIGN KEY (organization_id,registration_id)
        REFERENCES microsoft_broker_registrations(organization_id,registration_id),
    FOREIGN KEY (organization_id,principal_id) REFERENCES principals(organization_id,id)
);
ALTER TABLE microsoft_consent_sessions ENABLE ROW LEVEL SECURITY;
CREATE POLICY consent_session_scope ON microsoft_consent_sessions
    USING (organization_id=current_setting('ruleledger.organization_id',true))
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
