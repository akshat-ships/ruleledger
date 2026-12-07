# ADR-108 — Did the change land: a reading on the existing acknowledgement report

M32.

**Context.** Acknowledgements (M6a) and answer recall ("an answer you got relied on the earlier rule") measure that
people were told, not that they changed what they do. The improvement plan asked for a behaviour signal without new
features.

**Decision.** The owner's existing "Who has seen this" report (`GET /governance/changes/{id}/acknowledgements`) gains
a `landing` reading, computed from answers already recorded; no new table, route or screen:

- of the people whose recent answer relied on the earlier rule, how many have since asked again (and so got the
  current rule), and who has not;
- questions answered from this rule in the 14 days before the change and in the days since (up to 14). When there are
  at least three since and their daily rate is more than one and a half times the rate before, the panel says the
  change may not be clear.

An answer relies on a rule exactly as recall already decides it (the manifest names the claim or one of its
versions); one static query, at most 5,000 answers, counted in code.

**Rejected.** Matching free-text questions from connected channels to rules (fuzzy, and a second source of truth),
comprehension spot checks (a new flow; revisit with pilot data), a new table of landing results (derivable).

**Consequences.** Only questions asked through Ruleledger count; a floor that asks each other directly is invisible
here. The thresholds are a reading, not an alert.
