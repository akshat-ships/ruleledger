-- Sender filters for mailbox connections (M41, ADR-115). An owner can narrow a shared mailbox folder or Gmail label to
-- mail from named domains (a client's domain, subdomains included). The connector reads each message's From address
-- before the message itself, so mail from anyone else is never downloaded or stored. The folder or label stays the
-- scope the administrator approved; the filter can only narrow it.
--
-- One row per connection request, set when the connection is requested so the first sync is already filtered.
-- An empty list means every sender. Rows are updated in place (every change is in the governance audit), never deleted.

CREATE TABLE connection_sender_filters (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    request_id text NOT NULL,
    domains text[] NOT NULL CHECK (cardinality(domains) <= 50 AND array_position(domains, NULL) IS NULL),
    set_by text NOT NULL,
    set_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, request_id),
    FOREIGN KEY (organization_id, workspace_id, request_id) REFERENCES connector_onboarding_requests(organization_id, workspace_id, id),
    FOREIGN KEY (organization_id, set_by) REFERENCES principals(organization_id, id)
);

ALTER TABLE connection_sender_filters ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON connection_sender_filters
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));
