# ADR-068 — Triage of communications before extraction

E-mails, chat exports and meeting transcripts were extracted like documents, so greetings, discussion, questions and spoofed mail could all become proposals in an owner's queue. Ported from the legacy MVP (`app/ingest/triage.py`) with the product plan's labels.

**Units.** A communication revision is split into units: one e-mail; one chat message, with up to three earlier messages of its thread (or of a flat chat) as context; or a window of up to 12 consecutive transcript cues. Ordinary documents are not triaged.

**Labels.** decision, proposal, practice → extraction may read the unit; discussion, question, noise, spoof → kept as immutable evidence only. Questions are recorded for owners (`open_questions`), as input for knowledge gaps and expert capture (M6).

**Rules before models.** Failed DMARC, or failed SPF without a passing DKIM signature, is spoof; `Auto-Submitted` or an automatic-reply subject is noise; a bare courtesy message ("thanks", "ok", 👍) is noise. These never reach a model, so a spoofed "approved, change the bank account" message is neither sent to a model nor extracted. The e-mail parser now keeps the `Auto-Submitted` and `Authentication-Results` headers.

**Model.** The rest go to one batched call per 40 units (prompt `triage-v1`), with identifiers redacted in triage's own input and every item treated as untrusted data. Replies are validated per item: an unknown id, an unknown label or a model-assigned "spoof" is dropped and the unit stays untriaged (excluded from extraction, visible to the owner). Triage is metered under the extraction route and budget; a cheaper dedicated route is a later configuration change.

**Extraction.** It reads only blocks of units labelled for extraction, and makes no model call when there are none. A re-run does not repeat a proposal still awaiting the owner.

**Owner control.** An owner can relabel any unit (audited, `relabel_message`); runs never overwrite an existing label. The worker re-queues a revision's extraction when an owner relabel is newer than its last run, and a relabel during a run makes the run retry rather than stop. Owner reads use lock-free reads of immutable blocks, so the governance role needs no lock on `workspace_sources`. Migration 0049.

Not included: Graph connectors for Teams channels, meeting transcripts and Outlook mailboxes (next), sender-to-owner matching beyond the review policy, organization-domain checks for external senders, and re-triage when the prompt version changes.
