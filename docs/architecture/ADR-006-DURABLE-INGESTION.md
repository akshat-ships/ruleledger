# ADR-006 — Durable source intake and canonical parsing

Proposed internal slice. Use stable organization/source/revision identity, not content hash as identity. Hash and payload are compared on repeated registration; a changed payload under the same revision is rejected. Distinct resources preserve independent provenance. Register source, workspace assignment, revision, bounded synthetic bytes and job atomically. No permission grants or publication are implied.

Retain the legacy canonical-block and durable PostgreSQL worker approach. Parse UTF-8 plain text/Markdown with exact line locators initially. Unsupported, malformed, empty or oversized content needs review. Lease tokens fence stale attempts; completion and blocks are atomic; expired leases retry up to three attempts; terminal failures are visible. No AI extraction yet; parsed is not published.

Production S3 storage, resource limits for office/PDF/media parsers, malware screening, connector provenance/ACL sync, worker role isolation, review UI, extraction and exact candidate-to-block evidence validation are next gates. Current bytea is limited to 1 MiB and intended for synthetic validation only. No external upload endpoint or real customer material.
