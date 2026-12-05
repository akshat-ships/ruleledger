# ADR-087: Change cases group the mentions of one change

Status: accepted (M10b, 2026-12-05)

## Context

A rule change is usually said several times: in a meeting, confirmed in a chat, repeated by the client by email.
Each mention was extracted as its own proposal, so one change filled the owner's inbox several times, the
evidence for it was split, and a mention that disagreed (a lead saying the old value still applies) was just
another item rather than a visible conflict.

## Decision

- Every new proposal that names what it sets (`parameter`) is attached, inside the extraction transaction, to an
  open change case in the same workspace, or opens one. A mention joins a case when the scope is the same after
  client names are resolved through owner-recorded aliases ("NW" is Northwind), the subjects share at least two
  words covering half of the shorter one (with a few finance abbreviations expanded: PO, GRN, qty), the values are
  of the same kind (a percentage never merges with an amount), and it was said within 30 days of the case's last
  mention.
- Its relation to the case is recorded: first, supports (same value), restates (no comparable value) or
  contradicts (a different value).
- The owner's inbox shows one entry per case, under the earliest mention the owner may read, with the other
  mentions and a count of contradictions, which are listed first.
- Staging any mention stages the case: the other mentions the owner may read become evidence for the candidate,
  except contradictions (kept on the case for the audit trail); the case is no longer listed.
- Matching is deterministic and conservative: a missed merge leaves two entries; a wrong merge could hide a
  different change.

## Consequences

- Migration 0059 (`change_cases`, proposal `case_id`/`case_relation`); the governance role may update a case's
  status, candidate and staging time; the worker opens and extends cases.
- Each case records the first-mention time, which the lead-time clock will start from.
- Not yet: merging by meaning when the words differ completely (embeddings), letting an owner split or join cases
  by hand, and cases for proposals without a parameter.
