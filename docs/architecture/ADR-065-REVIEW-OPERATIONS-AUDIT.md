# ADR-065 — Review targets, overdue queue and append-only governance audit

Owners could see what changed (candidate review events, publications) but not who changed the governance setup itself (capabilities, bindings, catalog rules, source authority, conflicts, supersessions, topic risk and owners, entities), and nothing told them a review was late.

Every administrative change now writes a `governance_audit` row in the same transaction as the change: actor, action, subject and small structured details (identifiers, values and rationale; never rule statements or evidence text). A trigger rejects UPDATE and DELETE on the table, and the governance role is granted INSERT only, so entries cannot be edited or removed through the application.

Review targets are working days per risk (defaults: high-risk 1, normal 3; adjustable per workspace by an owner, audited). Working days skip weekends in the workspace's time zone (Asia/Kolkata for now); a weekend assignment starts the clock on Monday 09:00. `review_queue` lists pending reviews whose evidence the owner can currently read, with risk, the required reviewer, whether the assigned reviewer satisfies the policy, due time and overdue flag; it never returns statements.

`export_audit` returns one time-ordered stream combining the governance audit, candidate review events and publications for an owner-chosen window, refuses windows over a row limit instead of truncating silently, and records the export itself. Migration 0048.

Not included: public holidays and per-workspace time zones, automatic reassignment or reminders when a review is overdue (needs notifications, M6), and signed/hashed export files.
