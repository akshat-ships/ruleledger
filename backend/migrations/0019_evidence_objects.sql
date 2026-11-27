-- Original content can be inline (synthetic) or a version-pinned object, never both.
ALTER TABLE revision_payloads ALTER COLUMN payload DROP NOT NULL;
ALTER TABLE revision_payloads ADD COLUMN object_bucket text;
ALTER TABLE revision_payloads ADD COLUMN object_key text;
ALTER TABLE revision_payloads ADD COLUMN object_version text;
ALTER TABLE revision_payloads ADD COLUMN object_size integer;
ALTER TABLE revision_payloads ADD CONSTRAINT revision_payload_location CHECK (
    (payload IS NOT NULL AND object_bucket IS NULL AND object_key IS NULL AND object_version IS NULL AND object_size IS NULL)
    OR (payload IS NULL AND object_bucket IS NOT NULL AND length(object_bucket) BETWEEN 3 AND 63
        AND object_key IS NOT NULL AND length(object_key) BETWEEN 1 AND 1024
        AND object_version IS NOT NULL AND length(object_version) BETWEEN 1 AND 1024 AND object_version<>'null'
        AND object_size IS NOT NULL AND object_size BETWEEN 1 AND 1048576)
);
