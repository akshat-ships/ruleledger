# ADR-098: Rule health screen and retiring rules

Status: accepted (M18, 2026-12-06)

## Context

The worker's knowledge scan (`knowledge_scan`) has long found published rules whose every source was
superseded and pairs of current rules that set different values for the same thing. Nothing showed those findings to
anyone: the listing and decision functions had no route and no screen. Worse, the most common fix, ending a rule
that a newer SOP dropped, was impossible: publication could only add or replace a statement, and replacing a rule for
a period kept the old statement alive after it. An outdated rule could only stop answering by being overwritten.

## Decision

- **Retirement candidates.** A candidate of kind `retirement` names one current version and the date it stops
  applying. It goes through the same review, approval chain and audit as any change. On publication the version is
  retracted and re-recorded ending on that date, under the retirement's own publication; nothing is deleted, and
  as-of answers for earlier dates still return it. The change feed and notifications call it "Rule retired" with the
  date it no longer applies. The review recommendation is "Retire the rule from this date" with no value comparison.
- **Rule health** (Review → Rule health, owners): open findings with the rule(s) involved, their validity and the
  reason. For a rule on replaced sources, "Retire this rule…" (date, reviewer, reason) creates the retirement
  candidate and assigns the reviewer in one transaction; for two disagreeing rules the owner picks which one ends.
  "It's fine…" dismisses with a reason. Every action is audited; the finding records the candidate it led to.
- The scan no longer re-flags a version whose ending has been published.
- Routes: `GET /governance/findings`, `POST /governance/findings/{id}/retirement`, `POST /governance/findings/{id}/decision`.
  Migration 0069 adds the kind and requires a retirement to name its target and have no end date of its own.

## Consequences

- Hard rule "never present an outdated rule as current" can now be met for rules a newer document dropped.
- Retiring without a finding (an owner deciding on their own) is not on the screen yet; it is the same candidate.
- The saved conflicts queue from review (`authority.list_conflicts`) is still not shown separately: conflicts are
  shown inside each candidate review, which is where they are decided.
