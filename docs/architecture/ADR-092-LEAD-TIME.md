# ADR-092: Lead time per rule change, from timestamps we already keep

Status: accepted (M12, 2026-12-05)

## Context

The case company says a rule change takes about two weeks today, target one day. The product claims to close that
gap, but nothing measured it. Every moment needed is already recorded: the first mention in a change case, the
candidate's submission, each approval vote, the publication, notifications and acknowledgements.

## Decision

- A change's clock runs from when it was first **said** (earliest mention in its change case, else the earliest
  proposal it came from, else its submission) to **publication**. Segments: pickup (said to proposed), each
  approval step (opened to approved; parallel steps overlap), final review, and, separately, adoption (published
  to 80% of the people told having acknowledged).
- An owner report (`GET /governance/lead-times?days=`, web "Lead time"): median, 90th percentile, share
  published within a day, share adopted; each change with where it waited longest; changes still waiting and on
  which step; changes found in conversations but not yet proposed.
- Calendar time, not working time: the claim being tested is calendar time, and a weekend wait is a real wait.
- Changes on sources the owner cannot read still count (the clock is about the process); their text is withheld.

## Consequences

- "Two weeks before" is a baseline we do not have: it must be measured at the client before rollout (when was a
  change agreed, when did processors follow it) and compared with this report. Without that, the report shows
  where time goes, not that it fell.
- Changes typed in by hand start their clock at submission, which understates their lead time; pickup is zero.
