# ADR-056 — Communication formats as evidence

Ports the legacy MVP's text-format parsers and Teams export reader as `ingestion/communications.py`: HTML pages, e-mail (`message/rfc822`), meeting transcripts (WebVTT and SRT) and Microsoft Graph `chatMessage` exports (`application/json`). Standard library only (no new HTML dependency); scripts, styles, navigation, headers and footers are dropped and never evaluated.

Locators are citation-grade: `header:subject`, `body:paragraph:n`, `cue:n@HH:MM:SS` (cue count excludes the WebVTT header), `message:<id>@<createdDateTime>[:reply-to:<id>]`, `element:n`, `table:n:row:m`. E-mail keeps only what the message adds: quoted earlier messages and the sign-off are removed; attachments are listed by name in the email itself and enter as their own source revisions (forwarding addresses, M22; connected mailboxes, M54). Consecutive transcript cues from one speaker merge into one turn. Chat exports skip system and deleted messages. JSON that is not a chat export is refused rather than flattened.

Admission uses the existing reviewed binary quarantine path (ClamAV, original review attestation), because HTML and e-mail can carry active content and attachments. Text formats have no magic bytes, so `BINARY_MEDIA` now allows a content-signature check per format. Migration 0038 extends the upload media-type and block-kind constraints (`header`, `turn`).

These blocks are evidence of what people said, not approved rules. Triage (decision vs discussion vs question vs noise) and owner review are milestone M5 and decide whether anything becomes knowledge. Live Teams/Graph and mailbox connectors are separate work.
