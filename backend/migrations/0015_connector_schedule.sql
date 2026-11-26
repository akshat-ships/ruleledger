-- One lease per connection prevents overlapping scheduled content/ACL work.
CREATE TABLE connector_schedules (
    organization_id text NOT NULL,
    connection_id text NOT NULL,
    next_sync_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    next_refresh_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    blocked_until timestamptz NOT NULL DEFAULT clock_timestamp(),
    lease_token text,
    lease_kind text CHECK (lease_kind IN ('sync','refresh')),
    lease_until timestamptz,
    sync_failures integer NOT NULL DEFAULT 0 CHECK (sync_failures BETWEEN 0 AND 5),
    refresh_failures integer NOT NULL DEFAULT 0 CHECK (refresh_failures BETWEEN 0 AND 5),
    last_sync_at timestamptz,
    last_refresh_at timestamptz,
    last_error text CHECK (last_error IN ('provider_error','throttled','lease_expired')),
    PRIMARY KEY (organization_id,connection_id),
    FOREIGN KEY (organization_id,connection_id) REFERENCES connector_connections(organization_id,id),
    CHECK ((lease_token IS NULL)=(lease_kind IS NULL) AND (lease_token IS NULL)=(lease_until IS NULL))
);
CREATE INDEX connector_schedule_due ON connector_schedules(organization_id,blocked_until,next_sync_at,next_refresh_at);
ALTER TABLE connector_schedules ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON connector_schedules USING (organization_id=current_setting('ruleledger.organization_id',true)) WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
INSERT INTO connector_schedules (organization_id,connection_id) SELECT organization_id,id FROM connector_connections;
