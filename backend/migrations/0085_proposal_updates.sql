-- Updates for the person who proposed something (M53): their submission was taken in or turned down, or a rule change
-- from what they sent was published or not approved. Written in the same transaction as the decision; delivered by the
-- worker through the person's chosen channel (or kept in the app), and marked seen when they open "What you sent".
-- No text is stored: the reason is read from the decision itself, in the app, after a permission check.
CREATE TABLE proposal_updates (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    id text NOT NULL,
    principal_id text NOT NULL,
    event text NOT NULL CHECK (event IN ('taken_in','not_taken','published','not_approved')),
    subject_type text NOT NULL CHECK (subject_type IN ('submission','change')),
    subject_id text NOT NULL,
    actor_id text NOT NULL,
    actor_name text CHECK (actor_name IS NULL OR length(actor_name) BETWEEN 1 AND 200),  -- as the directory named them at decision time
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent','suppressed')),
    channel text CHECK (channel IS NULL OR channel ~ '^[a-z][a-z0-9-]{1,30}$'),
    settled_at timestamptz,
    seen_at timestamptz,
    PRIMARY KEY (organization_id, workspace_id, id),
    UNIQUE (organization_id, workspace_id, principal_id, event, subject_id),
    CHECK ((subject_type = 'submission') = (event IN ('taken_in','not_taken'))),
    CHECK (principal_id <> actor_id),
    CHECK ((status = 'pending') = (settled_at IS NULL)),
    CHECK ((status = 'sent') = (channel IS NOT NULL)),
    FOREIGN KEY (organization_id, workspace_id) REFERENCES workspaces(organization_id, id),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id),
    FOREIGN KEY (organization_id, actor_id) REFERENCES principals(organization_id, id)
);
CREATE INDEX proposal_updates_pending ON proposal_updates (organization_id, created_at) WHERE status = 'pending';
CREATE INDEX proposal_updates_unseen ON proposal_updates (organization_id, workspace_id, principal_id) WHERE seen_at IS NULL;
ALTER TABLE proposal_updates ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_read ON proposal_updates FOR SELECT USING (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY organization_insert ON proposal_updates FOR INSERT WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY organization_update ON proposal_updates FOR UPDATE USING (organization_id=current_setting('ruleledger.organization_id',true))
    WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
