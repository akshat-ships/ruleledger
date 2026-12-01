# ADR-063 — Risk-based review policy

Ports the legacy MVP's governance policy (`app/govern/policy.py`). The MVP let a registered sender's normal-risk change go live as provisional; Ruleledger never publishes without an independent reviewer, so that part is not ported. What is ported is who may approve.

Owners set a risk per catalog topic (`topic_policies`) and grant topic ownership per scope (`topic_owners`: `*` for all scopes, `{}` for the general rule, or a canonical applicability such as a client). Ownership is revoked, never deleted. With no explicit risk, a topic whose label matches a high-risk term of an enabled capability is high risk (AP: bank details, payment terms, TDS/GST/tax, vendor master, write-offs); an owner's explicit setting always wins.

Policy (pure, `domain/review_policy.py`): with no registered owner for the topic and scope (or no catalog entry), any assigned reviewer approves a normal-risk change, exactly as before the policy existed, and a high-risk change needs a workspace owner. With registered owners, a high-risk topic or a submitter who is not a registered owner of the topic and scope requires a registered owner to approve; otherwise any assigned reviewer approves. Rejection is never restricted.

Enforcement: assignment refuses a reviewer who could not approve (so the change is routed to someone who can); the reviewer preview includes the verdict and reasons, which are bound into the decision digest (a revocation after preview invalidates the decision); approval and corroboration re-check it. Migration 0046 adds both tables with organization row security and governance-role grants.

Not included: review SLAs, reassignment rules and audit export (later in M3); applying the policy to intake channels (chat, meetings, e-mail senders) arrives with triage in M5.
