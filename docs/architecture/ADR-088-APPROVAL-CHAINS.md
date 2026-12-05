# ADR-088: Configurable approval chains before publication

Status: accepted (M10c, 2026-12-05)

## Context

At the case company a rule change passes a team lead, a manager, the client and a final approver before processors
follow it. Ruleledger had a single final review (one reviewer, or the topic owner for high-risk topics), so the real
chain happened outside the product, by email, and nobody could see where a change was stuck. Chains differ by
client and by risk, and change over time.

## Decision

- An owner defines one current chain per risk level (normal, high). A chain is versioned and immutable: changing it
  creates a new version and retires the old one. A change keeps the chain it started with.
- A step has a position (1–8), a name, members, how many of them must approve (k of n), a deadline in working days,
  an optional person to escalate to, and an `external` flag for the client's step. Steps with the same position run
  in parallel; later positions open only when every earlier step has approved.
- The chain starts when a candidate is assigned for review. Each person votes once per change, on a digest of the
  change and its evidence plus the step name, so a vote on an edited change is refused. The person who proposed the
  change never votes, and nobody approves two steps. Any rejection rejects the chain and the candidate.
- An approver may hand their step to someone outside the chain; the delegate votes on their behalf and the vote
  records both people.
- Deadlines count working days in the workspace time zone. The worker records a reminder at half time and an
  escalation at the deadline. Neither ever approves anything.
- The final reviewer can approve or corroborate only after the chain has approved; they can always reject.
- Without a chain for that risk level, the final review works exactly as before.

## Consequences

- The chain is visible on the final review and in an Approvals tab, so a stuck change has a name and a due time.
- Reminders and escalations are recorded but not yet delivered by Teams or email (next milestone), and the client
  step is still voted by a member of the workspace; a signed single-change link and email-reply approval for client
  approvers who are not members are planned (M10d).
- Workspaces gained row-level security (the governance role now reads the workspace time zone).
