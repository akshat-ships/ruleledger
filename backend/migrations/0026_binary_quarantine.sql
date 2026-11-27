ALTER TABLE quarantined_uploads DROP CONSTRAINT quarantined_uploads_media_type_check;
ALTER TABLE quarantined_uploads DROP CONSTRAINT quarantined_uploads_payload_check;
ALTER TABLE quarantined_uploads ADD CHECK (media_type IN ('text/plain','text/markdown','application/pdf',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation'));
ALTER TABLE quarantined_uploads ADD CHECK (octet_length(payload) BETWEEN 1 AND
    CASE WHEN media_type IN ('text/plain','text/markdown') THEN 65536 ELSE 1048576 END);
ALTER TABLE quarantine_review_decisions ADD COLUMN reviewed_original boolean NOT NULL DEFAULT false;
