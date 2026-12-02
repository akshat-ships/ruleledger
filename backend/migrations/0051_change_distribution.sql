-- Change distribution: a change is a publication. Subscriptions, a fan-out log, a notification
-- outbox (delivery re-checks permission at send time) and acknowledgements.
CREATE TABLE change_subscriptions (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    principal_id text NOT NULL,
    topic_id text NOT NULL,  -- '*' for every topic
    active boolean NOT NULL DEFAULT true,  -- unsubscribing deactivates; rows are never deleted
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, principal_id, topic_id),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id)
);
CREATE TABLE change_fanout (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    publication_id text NOT NULL,
    notified integer NOT NULL CHECK (notified >= 0),
    fanned_out_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, publication_id),
    FOREIGN KEY (organization_id, workspace_id, publication_id) REFERENCES publications(organization_id, workspace_id, id)
);
CREATE TABLE notifications (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    principal_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('change','recall')),
    publication_id text NOT NULL,
    answer_job_id text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent','suppressed')),
    channel text CHECK (channel IS NULL OR channel ~ '^[a-z][a-z0-9-]{1,30}$'),
    settled_at timestamptz,
    PRIMARY KEY (organization_id, workspace_id, id),
    UNIQUE (organization_id, workspace_id, principal_id, kind, publication_id),
    CHECK ((kind = 'recall') = (answer_job_id IS NOT NULL)),
    CHECK ((status = 'pending') = (settled_at IS NULL)),
    CHECK ((status = 'sent') = (channel IS NOT NULL)),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id),
    FOREIGN KEY (organization_id, workspace_id, publication_id) REFERENCES publications(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, workspace_id, answer_job_id) REFERENCES answer_jobs(organization_id, workspace_id, id)
);
CREATE INDEX notifications_pending ON notifications (organization_id, created_at) WHERE status = 'pending';
CREATE TABLE change_acknowledgements (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    publication_id text NOT NULL,
    principal_id text NOT NULL,
    acknowledged_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, publication_id, principal_id),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id),
    FOREIGN KEY (organization_id, workspace_id, publication_id) REFERENCES publications(organization_id, workspace_id, id)
);
DO $$DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['change_subscriptions','change_fanout','notifications','change_acknowledgements'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY organization_read ON %I FOR SELECT USING (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
    EXECUTE format('CREATE POLICY organization_insert ON %I FOR INSERT WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
    EXECUTE format('CREATE POLICY organization_update ON %I FOR UPDATE USING (organization_id=current_setting(''ruleledger.organization_id'',true)) WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
  END LOOP;
END$$;
