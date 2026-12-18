# ADR-123: Telling the proposer what happened

Status: accepted (M53, 2026-12-18)

## Context

Someone who forwarded a Teams message, added Ruleledger to a meeting, wrote down know-how or proposed a rule change
could follow it in "What you sent" (M49), but only by going to look. Nobody told them it had been turned down, or that
a rule from their message was now in force. People stop contributing when they hear nothing back.

## Decision

- A decision records an update for the proposers in its own transaction (`proposal_updates`, migration 0085):
  - a submission taken in or not taken in (to its author);
  - a rule change published or not approved, whether by the final reviewer or by a rejection at any approval step,
    to whoever staged it and to whoever sent in a source its evidence comes from.
- The decider is never told about their own decision. One update per person, event and item.
- The worker sends updates the way the person chose for change notifications: e-mail or Teams immediately, in their
  daily digest, or not at all ("in the app only"). Someone no longer in the workspace gets nothing.
- What leaves Ruleledger: what happened, who decided, the date, and for a rule change its topic and rule name, but only
  if the person may still open its evidence (checked at send time). Never the rule text, the submission's content, or
  the reason, which may quote either. The message links to `/capture?tab=sent`, where all three are shown after the
  usual permission checks.
- The decider's display name is stored with the update when it is made, because the worker can't read the directory.
- In the app, Capture shows a count of items with news, "What you sent" marks them "Updated" for that visit, and opening
  the list marks them seen.

## Consequences

- The worker gains read access to `candidate_evidence` (locators only) to check access before naming a rule.
- Corroboration (attaching evidence to an existing rule) sends no update yet.
- The list only covers what Ruleledger decided; a person still doesn't hear when extraction finds nothing in what they
  sent.
