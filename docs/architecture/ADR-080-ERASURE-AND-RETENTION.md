# ADR-080 — Erasure, retention and audit export

Third part of M8. Gate: deletion removes derived data.

**Context.** Ruleledger's rule is that knowledge is retired, never deleted, so answers can be replayed as of any
date. Customers also need to remove content: a person's data on request, a client's documents when a contract ends,
something uploaded by mistake. Content flows far from the original file: text blocks, extraction proposals, triage,
candidates, rule wording, embeddings, stored answer cards, calculation outcomes, findings, edit drafts, submissions
and quarantined uploads.

**Decision.** Erasure is a governed exception to retire-never-delete, implemented in
`persistence/erasure.py` and exposed only through the administrator CLI:

- `purge_source` removes the content of a source (or chosen revisions) from every place it flows in one
  transaction: payloads nulled, text replaced with `[removed]`, embeddings deleted, rule versions redacted **and**
  retracted (so history shows a withdrawn rule, not a gap), answers that cited them marked `purged`, grants on the
  revisions revoked. Structure, ids and timestamps stay. A tombstone (`source_purges`) records the revisions, their
  SHA-256 digests, counts, requester, approver, reason and reference.
- `erase_person` removes what a person said and their contact and profile details, and turns off their access.
  Documents they submitted that became sources are listed, not purged, because other people's rules may cite them.
- Both need two different active owners. They cannot be undone.
- Object-store versions are recorded in `purged_objects` and deleted after commit by a separate, re-runnable step
  using a dedicated role with `s3:DeleteObjectVersion`, so a failed S3 call never leaves the database half-purged.
- Retention windows (answers, notifications, rejected uploads) have floors, are off until set, and never touch
  rules, audit logs or tombstones.
- Audit export unions governance audit, identity audit, purges and erasures in time order as hash-chained JSON Lines
  with a manifest; `verify` detects removed, reordered, edited or appended lines.

**How the gate is tested.** `tests/test_erasure.py` plants a unique phrase in the memo source and in every derived
location, purges the memo, then scans every text, JSON, array and binary column of every table in the schema and
requires zero hits; the same is done for a person's name and e-mail. It also checks that the other rule stays visible
on every content path, that the erased rule is gone on all of them, that answers return `purged`, that two-person
approval is enforced, the object deleter's retry, retention floors, and export tamper detection. Because the scan
reads the catalog, a future table that copies content without being covered by erasure fails the test once the
fixture writes to it.

**Consequences and limits.**
- Principal ids derived from user names remain in foreign keys and audit rows after erasure. Opaque ids are
  planned; until then it is stated in DATA_RETENTION.md and the DPA template.
- Dead tuples, WAL and backups hold erased content until vacuum and backup expiry; documented, not solved.
- Text already sent to a model provider is governed by that provider's terms (it was redacted before sending).
- The scan covers only locations the fixture writes to; a new derived table is caught only when a test writes
  content to it.
- The DPA is a template for counsel, not a contract.
