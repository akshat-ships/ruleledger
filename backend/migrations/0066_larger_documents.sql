-- Real documents (scanned PDFs, phone photos, long SOPs) are often over 1 MiB. Binary evidence may now be up to
-- 16 MiB (M15); text uploads stay at 64 KiB. Parsers keep their own limits on pages, blocks and extracted text.
ALTER TABLE revision_payloads DROP CONSTRAINT revision_payloads_payload_check;
ALTER TABLE revision_payloads ADD CONSTRAINT revision_payloads_payload_check CHECK (octet_length(payload) BETWEEN 1 AND 16777216);
ALTER TABLE quarantined_uploads DROP CONSTRAINT quarantined_uploads_check;
ALTER TABLE quarantined_uploads ADD CONSTRAINT quarantined_uploads_check CHECK (octet_length(payload) BETWEEN 1 AND
    CASE WHEN media_type IN ('text/plain','text/markdown') THEN 65536 ELSE 16777216 END);
ALTER TABLE upload_reservations DROP CONSTRAINT upload_reservations_check;
ALTER TABLE upload_reservations ADD CONSTRAINT upload_reservations_check CHECK (size_bytes BETWEEN 1 AND
    CASE WHEN media_type IN ('text/plain','text/markdown') THEN 65536 ELSE 16777216 END);
ALTER TABLE revision_payloads DROP CONSTRAINT revision_payload_location;
ALTER TABLE revision_payloads ADD CONSTRAINT revision_payload_location CHECK (
    (purged_at IS NOT NULL AND payload IS NULL AND object_bucket IS NULL AND object_key IS NULL AND object_version IS NULL AND object_size IS NULL)
    OR (purged_at IS NULL AND payload IS NOT NULL AND object_bucket IS NULL AND object_key IS NULL AND object_version IS NULL AND object_size IS NULL)
    OR (purged_at IS NULL AND payload IS NULL AND object_bucket IS NOT NULL AND length(object_bucket) BETWEEN 3 AND 63
        AND object_key IS NOT NULL AND length(object_key) BETWEEN 1 AND 1024 AND object_version IS NOT NULL
        AND length(object_version) BETWEEN 1 AND 1024 AND object_version <> 'null' AND object_size IS NOT NULL AND object_size BETWEEN 1 AND 16777216));
ALTER TABLE quarantined_uploads DROP CONSTRAINT quarantine_payload_location;
ALTER TABLE quarantined_uploads ADD CONSTRAINT quarantine_payload_location CHECK (
    (purged_at IS NOT NULL AND payload IS NULL AND object_bucket IS NULL AND object_key IS NULL AND object_version IS NULL AND object_size IS NULL)
    OR (purged_at IS NULL AND payload IS NOT NULL AND object_bucket IS NULL AND object_key IS NULL AND object_version IS NULL AND object_size IS NULL)
    OR (purged_at IS NULL AND payload IS NULL AND object_bucket IS NOT NULL AND length(object_bucket) BETWEEN 3 AND 63
        AND object_key IS NOT NULL AND length(object_key) BETWEEN 1 AND 1024 AND object_version IS NOT NULL
        AND length(object_version) BETWEEN 1 AND 1024 AND object_version <> 'null' AND object_size IS NOT NULL
        AND object_size BETWEEN 1 AND CASE WHEN media_type IN ('text/plain','text/markdown') THEN 65536 ELSE 16777216 END));

-- Text that was read from a scan or photo by OCR carries its confidence (0-100), shown next to the quote.
ALTER TABLE canonical_blocks ADD COLUMN ocr_confidence smallint CHECK (ocr_confidence BETWEEN 0 AND 100);

-- Page images (scans, phone photos) are admitted through the same reviewed quarantine and read by OCR on the worker.
ALTER TABLE quarantined_uploads DROP CONSTRAINT quarantined_uploads_media_type_check;
ALTER TABLE quarantined_uploads ADD CONSTRAINT quarantined_uploads_media_type_check
    CHECK (media_type IN ('text/plain','text/markdown','application/pdf',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'text/html','message/rfc822','text/vtt','application/x-subrip','application/json','image/png','image/jpeg','image/tiff'));
ALTER TABLE upload_reservations DROP CONSTRAINT upload_reservations_media_type_check;
ALTER TABLE upload_reservations ADD CONSTRAINT upload_reservations_media_type_check
    CHECK (media_type IN ('text/plain','text/markdown','application/pdf',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'text/html','message/rfc822','text/vtt','application/x-subrip','application/json','image/png','image/jpeg','image/tiff'));
