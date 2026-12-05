# ADR-086: Effective dates are resolved in code from the words and the sent time

Status: accepted (M10a, 2026-12-05)

## Context

Rule changes are usually said relatively: "from Monday", "w.e.f. 1st April", "agle mahine se". Extraction kept an
effective date only when the model saw an explicit ISO date, so most real changes arrived undated, and the review
form then defaulted the date to today: a silent, wrong guess. Dates also crossed the API as UTC midnight, which is
5:30 am in India.

## Decision

- The model copies the exact words that say when (`effective_phrase`); code checks they occur in the block and drops
  them otherwise. The model never computes a date.
- `domain/dates.py` resolves the words deterministically against when they were written: a chat message's own
  timestamp, else an email's Date header, else when the revision was received; in the workspace's time zone
  (`workspaces.time_zone`, default Asia/Kolkata). Indian forms: day/month order, financial years starting 1 April,
  common Hinglish ("aaj se", "kal se", "Monday se", "agle hafte/mahine se"). "tak" (until) and "by" (deadline) are
  never read as a start.
- Every result has a basis: stated, resolved, ambiguous (a reading was chosen but another exists) or unresolved.
  Unknown phrases are unresolved, never today.
- The reviewer sees the words, when they were written, the resolved date and the basis. An unresolved date starts
  empty; an ambiguous one must be explicitly checked before it can be sent for review.
- The API accepts `valid_from_date` (a calendar date), converted to the start of that day in the workspace's zone.
  `valid_from` (a timestamp) still works; exactly one must be given.

## Consequences

- Prompt version `proposal-v5`; earlier extraction runs stay cached under their own version.
- Migration 0058 adds the columns; existing proposals with a date become `stated`.
- Not covered yet: dates tied to events ("after the March close", "once the client signs"), which stay unresolved
  for a person to enter; client workspaces in other time zones need their zone set at onboarding.
