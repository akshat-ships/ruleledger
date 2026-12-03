# ADR-079 — Permission regression suite (access matrix)

Second part of M8. `tests/test_access_matrix.py` is the specification of who sees what, checked against
PostgreSQL on every pull request; `docs/security/ACCESS_MATRIX.md` is generated from it and a test fails if they
differ, so the document handed to a buyer cannot drift from what is tested.

**Shape.** Nine personas (owner, reviewer, employees with full, partial and no source access, a member of another
workspace with grants, a deactivated person, an unlinked identity, an identity from another organization) against
21 paths: exact lookup, lexical, vector and hybrid search, one's own answer, the Teams answer card, the change feed,
in-app notifications, sent notifications, the agent API through a real token, other people's questions, escalations,
the expert's view of a question, review evidence and queues, and the owner-only inventory, acknowledgement report,
review deadlines, submissions, setup and audit export. Two rules cite different sources, so each content cell is the
exact set of rules visible, which catches partial leaks; every path has both allowed and denied cells, so a probe
that returns nothing for everyone would fail.

**When access ends.** From an employee who sees both rules and already has answers, a queued Teams reply, a
subscription and a pending notification, each of five changes (grant revoked, grant expired, membership ended,
person deactivated, identity link off) is applied and all ten content paths are checked again; a reviewer losing
a grant loses the evidence passages; a person disabled in Entra over SCIM loses access under both their sign-in and
Teams identities.

**Finding fixed.** Notification fan-out and delivery treated someone as reachable when their principal and
membership were active, without checking that they could still sign in. A person whose identity links were all
turned off (for example a leaver whose principal was left active) would still have been emailed rule topics.
"Active" for notifications now also requires an active identity link.

**Not covered here.** Capability calculations (covered by their own database tests), document upload review
(covered by the quarantine tests), and anything that needs a real tenant.
