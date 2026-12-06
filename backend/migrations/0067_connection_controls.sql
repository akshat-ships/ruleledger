-- Owners can pause a connection (nothing is fetched; what was read stays citable) and resume it (M16).
-- Disconnecting already existed in code (status 'disconnected', access to its evidence withdrawn); it is now
-- reachable from the app with an impact preview, and every pause, resume and disconnect is audited.
ALTER TABLE connector_connections ADD COLUMN paused_at timestamptz;
ALTER TABLE connector_connections ADD COLUMN paused_by text;
ALTER TABLE connector_connections ADD CONSTRAINT connector_connections_paused_by
    FOREIGN KEY (organization_id, paused_by) REFERENCES principals(organization_id, id);
ALTER TABLE connector_connections ADD CONSTRAINT connector_connections_pause_pair
    CHECK ((paused_at IS NULL) = (paused_by IS NULL));

-- Disconnecting withdraws access to the connection's evidence in the same transaction. Governance rows on
-- revision_access_grants were lock-only (WITH CHECK false); this adds one narrow path: an active grant may become
-- revoked, nothing else: the new row must be revoked, and only organization_id and revoked_at carry UPDATE privilege
-- for this role. Restoring access stays with the connector worker (its ACL refresh re-grants current members).
CREATE POLICY organization_revoke ON revision_access_grants FOR UPDATE
    USING (organization_id = current_setting('ruleledger.organization_id', true) AND revoked_at IS NULL)
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true) AND revoked_at IS NOT NULL);


-- Disconnecting is final for every role (activation was already refused after it): a disconnected connection never
-- becomes live again, so the owner-facing switch cannot be used to turn a connection back on.
CREATE FUNCTION connector_disconnect_final() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status = 'disconnected' AND (NEW.status <> 'disconnected' OR NEW.paused_at IS NOT NULL) THEN
        RAISE EXCEPTION 'A disconnected connection cannot be turned back on';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER connector_disconnect_final BEFORE UPDATE ON connector_connections
    FOR EACH ROW EXECUTE FUNCTION connector_disconnect_final();
