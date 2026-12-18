# ADR-125: Retention per source

Status: accepted (M55, 2026-12-18)

## Context

Retention (ADR-080) covered answers, notifications and rejected uploads. Everything that came in through a
connection or forwarding address was kept forever. Most of it is chatter: Teams threads that decided nothing,
notices, thank-yous. Keeping personal data with no purpose works against the DPDP Act's storage limitation, and
customers asked for "delete what we don't need after a year".

Removing a source that a rule cites retires the rule (purge-source), so plain time-based deletion of sources would
silently remove rules. That can't be how retention works.

## Decision

- An administrator sets, per connection or forwarding address, a period (30 to 3650 days, or keep everything, the
  default) after which content that never became part of a rule is removed (`source_retention_rules`, migration 0087).
- A revision is removed only if no rule version (current or past) cites it, no proposed change uses it, and no
  possible rule from it is waiting for the owner. Attachments are judged on their own.
- Removal reuses purge-source's removal for those revisions and its tombstone, so there is one deletion path. The
  tombstone's requester is the administrator who set the rule; the approver is the rule itself
  (`retention:<kind>:<id>`), since no second person approves each daily run.
- Unlike an erasure, the source keeps its identity: the item still exists at the provider. A removed revision seen
  again by its connector is a no-op, so it isn't stored again.
- Shortening the period in the app asks for confirmation, naming what will be removed and that it can't be undone.
- Applied by the existing daily `apply-retention` operator job, at most 500 revisions per run.

## Consequences

- The administration role can read the names, providers and status of connections and forwarding addresses (not
  their collection ids, allowed domains or content).
- Retention still depends on the operator scheduling `apply-retention`; nothing runs it inside the app.
- Manual uploads and "Send to Ruleledger" items have no per-source rule; they were deliberately submitted, and are
  removed by purge-source.
