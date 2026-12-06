-- Forwarding addresses (M22): a client CCs or forwards a rule-change email to a workspace address and it is captured
-- as evidence, from allowed sender domains only and only when the receiving mail service says the sender
-- authenticated (DMARC). Who may read captured mail is set on the address and applied through source audiences.
CREATE TABLE inbound_addresses (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    local_part text NOT NULL UNIQUE CHECK (local_part ~ '^[a-z0-9][a-z0-9-]{5,62}$'),
    label text NOT NULL CHECK (length(btrim(label)) BETWEEN 1 AND 80),
    allowed_domains text[] NOT NULL CHECK (cardinality(allowed_domains) BETWEEN 1 AND 20),
    audience text NOT NULL CHECK (audience IN ('workspace','reviewers','owners')),
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    disabled_at timestamptz,
    disabled_by text,
    PRIMARY KEY (organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id),
    FOREIGN KEY (organization_id, created_by) REFERENCES principals(organization_id, id),
    FOREIGN KEY (organization_id, disabled_by) REFERENCES principals(organization_id, id),
    CHECK ((disabled_at IS NULL) = (disabled_by IS NULL))
);
ALTER TABLE inbound_addresses ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON inbound_addresses
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));

-- What arrived, accepted or not. No content, no full addresses: the sender's domain and a hash of the Message-ID.
CREATE TABLE inbound_email_log (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    address_id text NOT NULL,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    sender_domain text CHECK (length(sender_domain) <= 253),
    message_hash text NOT NULL CHECK (message_hash ~ '^[0-9a-f]{64}$'),
    outcome text NOT NULL CHECK (outcome IN ('accepted','duplicate','sender_not_allowed','unauthenticated','address_disabled','malformed')),
    source_id text,
    FOREIGN KEY (organization_id, workspace_id, address_id) REFERENCES inbound_addresses(organization_id, workspace_id, id)
);
CREATE INDEX inbound_email_log_recent ON inbound_email_log (organization_id, workspace_id, address_id, received_at DESC);
ALTER TABLE inbound_email_log ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON inbound_email_log
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));

-- The receiving endpoint learns the tenant from the recipient address alone. This is the only lookup that runs before
-- the organization fence is set, and it returns nothing but the scope of one active address.
CREATE FUNCTION inbound_route(p_local_part text) RETURNS TABLE (organization_id text, workspace_id text, address_id text)
    LANGUAGE sql STABLE SECURITY DEFINER AS $$
    SELECT a.organization_id, a.workspace_id, a.id FROM inbound_addresses a WHERE a.local_part = p_local_part
$$;
DO $$ BEGIN
    -- Pin the lookup to this schema so a caller's search_path cannot redirect it.
    EXECUTE format('ALTER FUNCTION inbound_route(text) SET search_path = %I, pg_temp', current_schema());
END $$;
REVOKE ALL ON FUNCTION inbound_route(text) FROM PUBLIC;
