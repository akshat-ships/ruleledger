# ADR-121: The Value page and the pilot baseline

Status: accepted (M50, 2026-12-17)

## Context

A pilot buyer asks one question at the end: did this beat how we worked before? The product had pieces of the
answer: lead time, answer trust, the noise filter per connection. It had no single view and no "before" to compare
against. The real competitor is shared folders and asking a senior colleague, so the comparison has to be against
the team's own numbers, measured before the pilot starts.

## Decision

- **Insights → Value** (owner only, period 30/90/366 days) shows three things.
  - **The funnel:** messages read (and documents), set aside as noise, possible rule changes, proposals found, sent
    for review, approved and live, and not approved. Underneath it, what the background scan caught: pairs of rules
    that disagree, and rules whose source was replaced.
  - **What people got:** questions answered from the rules, questions that needed an expert (and how many the rules
    didn't cover), the share of answers rated helpful, and the median time from decision to live rule, reusing the
    lead-time report.
  - **Before the pilot and now:** four measures the owner records before the pilot, each with how it was measured
    and when. These are minutes to find a rule, expert questions a week, days from decision to SOP update, and
    rework a month. Ruleledger fills in "now" where it can measure it: expert questions a week, and decision to live
    rule. It doesn't record how long a person spends looking, so lookup time has no "now". It shows an estimate of
    hours saved instead, and states the formula. Rework happens outside Ruleledger, so the owner records that "now"
    too, and it is labelled as their own measurement. The API refuses an owner's "now" for the measures Ruleledger
    measures itself.
- Baselines live in `value_baselines`, one row per measure, updated in place and audited. Counts and durations
  only: no rule or message text, and no names.

## Consequences

- A pilot can't show value unless the baseline was recorded at the start. The page says so, and the pilot terms
  should ask for it.
- The comparison is only as good as the owner's baseline measurement. The basis is shown next to every number, so
  a reader can judge it.
- Not measured: how long a person actually spends finding a rule with Ruleledger. Adding timing around answers would
  fix that.
