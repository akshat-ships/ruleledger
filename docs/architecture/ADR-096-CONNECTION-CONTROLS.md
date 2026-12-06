# ADR-096: Pausing and disconnecting connections from the app

Status: accepted (M16, 2026-12-06)

## Context

Owners could request and watch connections (ADR-094) but not switch one off. A `disconnect` function existed in
code only, and it does more than the word suggests: it withdraws every person's access to the evidence the
connection brought in. Answers never show a rule whose evidence the reader cannot open, so every published rule
quoting that channel or mailbox silently stops being answered. A client's IT or security review will ask "how do we
stop it?", and the honest answer must not be "an engineer runs a function".

## Decision

- **Pause / resume** (Sources → Connections, owners): a paused connection is not scheduled and provider signals
  (Teams, Slack events) are ignored; everything already read stays readable and citable. Resuming moves the next
  sync to now so missed messages are fetched. A sync already running when pausing finishes normally.
- **Disconnect, with the impact first**: the owner sees how many items the connection brought in and which
  *current* rules quote it (up to ten statements, plus a count), gives a reason and, if any rule is affected, ticks
  that those rules will stop being answered. The request carries the count the owner saw; if it changed meanwhile
  (a rule was published from the connection), the server refuses with the new count and the screen shows the new
  list. "Pause instead" is offered next to it.
- Disconnecting is permanent and enforced by the database for every role (trigger): a disconnected connection
  cannot be set live or paused again; reconnecting is a new request with a new administrator approval.
- Every pause, resume and disconnect is in the append-only governance audit; a disconnect records the reason, the
  number of rules withdrawn and their claim IDs (no rule text).
- **Least privilege**: the governance role gains UPDATE on `connector_connections(status, generation, paused_at,
  paused_by)` and on `revision_access_grants(revoked_at)`, plus one RLS policy that only lets an *active* grant become
  *revoked* (no restoring, no other columns). Restoring access stays with the connector worker's ACL refresh.

## Consequences

- Owners can stop collection in seconds and know exactly what a disconnect costs before doing it.
- A disconnect still takes rules out of answers; there is no "keep the rule, drop the source" path. The owner is
  told to republish from another source first. A future "re-evidence" flow could make that one step.
- Erasure (deleting the stored messages) remains a separate, existing process; disconnecting withdraws access but
  keeps the evidence for audit.
