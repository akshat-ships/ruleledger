-- Communication evidence: HTML pages, e-mail, meeting transcripts (VTT/SRT) and chat exports.
-- Admitted through the same reviewed binary quarantine path as Office/PDF files.
ALTER TABLE canonical_blocks DROP CONSTRAINT canonical_blocks_kind_check;
ALTER TABLE canonical_blocks ADD CONSTRAINT canonical_blocks_kind_check
    CHECK (kind IN ('heading','paragraph','list_item','table_row','header','turn'));
ALTER TABLE quarantined_uploads DROP CONSTRAINT quarantined_uploads_media_type_check;
ALTER TABLE quarantined_uploads ADD CONSTRAINT quarantined_uploads_media_type_check
    CHECK (media_type IN ('text/plain','text/markdown','application/pdf',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'text/html','message/rfc822','text/vtt','application/x-subrip','application/json'));
ALTER TABLE upload_reservations DROP CONSTRAINT upload_reservations_media_type_check;
ALTER TABLE upload_reservations ADD CONSTRAINT upload_reservations_media_type_check
    CHECK (media_type IN ('text/plain','text/markdown','application/pdf',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'text/html','message/rfc822','text/vtt','application/x-subrip','application/json'));
