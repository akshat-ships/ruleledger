CREATE TABLE candidate_reviews (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    candidate_id text NOT NULL,
    reviewer_id text NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
    publication_id text,
    PRIMARY KEY (organization_id,workspace_id,candidate_id),
    FOREIGN KEY (organization_id,workspace_id,candidate_id) REFERENCES candidates(organization_id,workspace_id,id),
    FOREIGN KEY (organization_id,workspace_id,reviewer_id) REFERENCES workspace_memberships(organization_id,workspace_id,principal_id),
    FOREIGN KEY (organization_id,workspace_id,publication_id) REFERENCES publications(organization_id,workspace_id,id),
    CHECK ((status='approved')=(publication_id IS NOT NULL))
);
CREATE INDEX candidate_review_queue ON candidate_reviews(organization_id,workspace_id,reviewer_id,status,candidate_id);
CREATE TABLE candidate_review_events (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    candidate_id text NOT NULL,
    id text NOT NULL,
    actor_id text NOT NULL,
    reviewer_id text NOT NULL,
    action text NOT NULL CHECK (action IN ('assigned','approved','rejected')),
    rationale text NOT NULL CHECK (length(btrim(rationale)) BETWEEN 1 AND 2000),
    review_digest text,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id,workspace_id,candidate_id,id),
    FOREIGN KEY (organization_id,workspace_id,candidate_id) REFERENCES candidate_reviews(organization_id,workspace_id,candidate_id),
    FOREIGN KEY (organization_id,actor_id) REFERENCES principals(organization_id,id),
    FOREIGN KEY (organization_id,reviewer_id) REFERENCES principals(organization_id,id),
    CHECK ((action='assigned')=(review_digest IS NULL))
);
-- Requester explicitly consents to sharing the question with its assigned reviewer.
ALTER TABLE answer_jobs ADD UNIQUE (organization_id,workspace_id,id);
CREATE TABLE question_reviews (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    job_id text NOT NULL,
    reviewer_id text NOT NULL,
    assigned_by text NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','resolved','dismissed')),
    resolution text,
    assigned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    resolved_at timestamptz,
    PRIMARY KEY (organization_id,workspace_id,job_id),
    FOREIGN KEY (organization_id,workspace_id,job_id) REFERENCES answer_jobs(organization_id,workspace_id,id),
    FOREIGN KEY (organization_id,workspace_id,reviewer_id) REFERENCES workspace_memberships(organization_id,workspace_id,principal_id),
    FOREIGN KEY (organization_id,assigned_by) REFERENCES principals(organization_id,id),
    CHECK ((status='pending')=(resolution IS NULL AND resolved_at IS NULL)),
    CHECK ((resolution IS NULL)=(resolved_at IS NULL))
);
CREATE INDEX question_review_queue ON question_reviews(organization_id,workspace_id,reviewer_id,status);
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['candidate_reviews','candidate_review_events','question_reviews'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('CREATE POLICY organization_scope ON %I USING (organization_id=current_setting(''ruleledger.organization_id'',true)) WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))',t);
    END LOOP;
END $$;
