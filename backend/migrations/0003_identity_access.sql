-- Identity binding and explicit, expiring source-revision access grants.
-- Identity verification and connector ACL synchronization are future adapters.
CREATE TABLE identity_bindings (
    organization_id text NOT NULL,
    issuer text NOT NULL CHECK (length(btrim(issuer)) > 0),
    subject text NOT NULL CHECK (length(btrim(subject)) > 0),
    principal_id text NOT NULL,
    active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (organization_id, issuer, subject),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id)
);
CREATE TABLE revision_access_grants (
    organization_id text NOT NULL,
    source_id text NOT NULL,
    revision_id text NOT NULL,
    principal_id text NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    PRIMARY KEY (organization_id, source_id, revision_id, principal_id),
    FOREIGN KEY (organization_id, source_id, revision_id) REFERENCES source_revisions(organization_id, source_id, id),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id)
);
CREATE INDEX revision_access_by_principal ON revision_access_grants (organization_id, principal_id);
