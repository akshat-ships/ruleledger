ALTER TABLE quarantined_uploads ALTER COLUMN payload DROP NOT NULL;
ALTER TABLE quarantined_uploads ADD COLUMN object_bucket text;
ALTER TABLE quarantined_uploads ADD COLUMN object_key text;
ALTER TABLE quarantined_uploads ADD COLUMN object_version text;
ALTER TABLE quarantined_uploads ADD COLUMN object_size integer;
ALTER TABLE quarantined_uploads ADD CONSTRAINT quarantine_payload_location CHECK (
    (payload IS NOT NULL AND object_bucket IS NULL AND object_key IS NULL AND object_version IS NULL AND object_size IS NULL)
    OR (payload IS NULL AND object_bucket IS NOT NULL AND length(object_bucket) BETWEEN 3 AND 63
        AND object_key IS NOT NULL AND length(object_key) BETWEEN 1 AND 1024
        AND object_version IS NOT NULL AND length(object_version) BETWEEN 1 AND 1024 AND object_version<>'null'
        AND object_size IS NOT NULL AND object_size BETWEEN 1 AND CASE WHEN media_type IN ('text/plain','text/markdown') THEN 65536 ELSE 1048576 END)
);
