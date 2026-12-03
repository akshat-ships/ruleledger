-- Retention and erasure (M8c): purge a source and everything derived from it, erase a person's own data,
-- time-based retention, and tombstones that record what was removed without keeping the content.
-- This is the one governed exception to "originals are never deleted": erasure required by law.

CREATE TABLE source_purges (
    organization_id text NOT NULL,
    id text NOT NULL,
    source_id text NOT NULL,
    revision_ids text[] NOT NULL CHECK (cardinality(revision_ids) BETWEEN 1 AND 10000),
    content_digests text[] NOT NULL,
    requested_by text NOT NULL CHECK (length(requested_by) BETWEEN 1 AND 200),
    approved_by text NOT NULL CHECK (length(approved_by) BETWEEN 1 AND 200),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 1000),
    reference text CHECK (reference IS NULL OR length(reference) <= 200),
    counts jsonb NOT NULL CHECK (jsonb_typeof(counts)='object'),
    purged_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (requested_by <> approved_by),
    PRIMARY KEY (organization_id, id)
);

CREATE TABLE person_erasures (
    organization_id text NOT NULL,
    id text NOT NULL,
    principal_id text NOT NULL,
    requested_by text NOT NULL CHECK (length(requested_by) BETWEEN 1 AND 200),
    approved_by text NOT NULL CHECK (length(approved_by) BETWEEN 1 AND 200),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 1000),
    reference text CHECK (reference IS NULL OR length(reference) <= 200),
    counts jsonb NOT NULL CHECK (jsonb_typeof(counts)='object'),
    erased_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (requested_by <> approved_by),
    PRIMARY KEY (organization_id, id),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id)
);

-- Object-store versions to delete after a purge commits; retried until done.
CREATE TABLE purged_objects (
    organization_id text NOT NULL,
    purge_id text NOT NULL,
    bucket text NOT NULL,
    object_key text NOT NULL,
    object_version text NOT NULL,
    deleted_at timestamptz,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    PRIMARY KEY (organization_id, bucket, object_key, object_version)
);

-- Time-based retention, set per organization by an administrator. Nothing is removed by time until set.
CREATE TABLE retention_policies (
    organization_id text PRIMARY KEY REFERENCES organizations(id),
    answer_days integer NOT NULL CHECK (answer_days BETWEEN 30 AND 3650),
    notification_days integer NOT NULL CHECK (notification_days BETWEEN 30 AND 3650),
    rejected_upload_days integer NOT NULL CHECK (rejected_upload_days BETWEEN 7 AND 3650),
    set_by text NOT NULL,
    set_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- Purged originals keep their row (digest, dates) without content.
ALTER TABLE revision_payloads ADD COLUMN purged_at timestamptz;
ALTER TABLE revision_payloads DROP CONSTRAINT revision_payload_location;
ALTER TABLE revision_payloads ADD CONSTRAINT revision_payload_location CHECK (
    (purged_at IS NOT NULL AND payload IS NULL AND object_bucket IS NULL AND object_key IS NULL AND object_version IS NULL AND object_size IS NULL)
    OR (purged_at IS NULL AND payload IS NOT NULL AND object_bucket IS NULL AND object_key IS NULL AND object_version IS NULL AND object_size IS NULL)
    OR (purged_at IS NULL AND payload IS NULL AND object_bucket IS NOT NULL AND length(object_bucket) BETWEEN 3 AND 63
        AND object_key IS NOT NULL AND length(object_key) BETWEEN 1 AND 1024
        AND object_version IS NOT NULL AND length(object_version) BETWEEN 1 AND 1024 AND object_version<>'null'
        AND object_size IS NOT NULL AND object_size BETWEEN 1 AND 1048576)
);
ALTER TABLE quarantined_uploads ADD COLUMN purged_at timestamptz;
ALTER TABLE quarantined_uploads DROP CONSTRAINT quarantine_payload_location;
ALTER TABLE quarantined_uploads ADD CONSTRAINT quarantine_payload_location CHECK (
    (purged_at IS NOT NULL AND payload IS NULL AND object_bucket IS NULL AND object_key IS NULL AND object_version IS NULL AND object_size IS NULL)
    OR (purged_at IS NULL AND payload IS NOT NULL AND object_bucket IS NULL AND object_key IS NULL AND object_version IS NULL AND object_size IS NULL)
    OR (purged_at IS NULL AND payload IS NULL AND object_bucket IS NOT NULL AND length(object_bucket) BETWEEN 3 AND 63
        AND object_key IS NOT NULL AND length(object_key) BETWEEN 1 AND 1024
        AND object_version IS NOT NULL AND length(object_version) BETWEEN 1 AND 1024 AND object_version<>'null'
        AND object_size IS NOT NULL AND object_size BETWEEN 1 AND CASE WHEN media_type IN ('text/plain','text/markdown') THEN 65536 ELSE 1048576 END)
);
ALTER TABLE claim_versions ADD COLUMN purged_at timestamptz;

-- An answer whose content was removed keeps only its status.
ALTER TABLE answer_jobs DROP CONSTRAINT answer_jobs_status_check;
ALTER TABLE answer_jobs ADD CONSTRAINT answer_jobs_status_check
    CHECK (status IN ('queued','running','answered','needs_review','failed','purged'));

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['source_purges','person_erasures','purged_objects','retention_policies'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY organization_scope ON %I USING (organization_id=current_setting(''ruleledger.organization_id'',true))
            WITH CHECK (organization_id=current_setting(''ruleledger.organization_id'',true))', t);
    END LOOP;
END $$;
