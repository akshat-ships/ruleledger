# ADR-070 — Change feed, answer recall, notifications and acknowledgements

People relied on rules without hearing when they changed. Ported from the legacy MVP (`app/distribute/feed.py`, `recall.py`) onto Ruleledger's model.

**A change is a publication.** Its new version is the one `claim_versions` row carrying the publication's ID; `predecessor_version_id` names the version it replaced (re-inserted pieces of older beliefs keep their own publication). So the feed shows exactly "from what to what", effective when, approved by whom, and the topic's risk (owner-set, else the capability default).

**Who is told.** The worker's `distribute` stage fans out each publication once:
- subscribers to the topic or to everything (`change_subscriptions`; unsubscribing deactivates, rows are never deleted);
- answer recall: each person's latest answer from the 30 days before the change that relied on the changed claim (verified answers name claims, calculations name versions). Answers about an earlier date are not recalled.

**Permission is checked three times.** At fan-out, a recipient must be an active member who can read the new version's evidence, or no notification is created. At delivery (`deliver(send)`), the same check runs again; anyone who left or lost access in between is suppressed, never sent. When listing the feed or notifications, the check runs once more, and the previous wording is withheld when its evidence is not readable.

**Delivery** goes through an injected `send(principal, kind, message) -> channel`; a failing send stays pending and is retried. Teams and e-mail senders and the daily digest come in M6b.

**Acknowledgements.** Members acknowledge changes they can read; owners get a report per change (notified, acknowledged, outstanding among those who still have access, who relied on it).

**Restricted roles.** The worker claims a change by inserting its fan-out record (no lock on `publications`, which it cannot update); the governance role manages subscriptions and acknowledgements with no DELETE. Migration 0051.

Not included: Teams/e-mail delivery, digest, document edit drafts (M6b); subscriptions by client or role; escalation of overdue acknowledgements.
