# ADR-110 — One grant plan for every database role, provisioned and proved by the migration task

M34.

**Context.** Every restricted role's start-up check already encodes its exact column contract, but nothing created
roles to match outside synthetic staging, whose bootstrap was a separate hand-written copy. Production activation
asked a person to write the grants for nine roles by hand from those checks. The staging database is private (no
bastion), so a provisioning script run from a laptop could not reach it anyway.

**Decision.**

- `ruleledger.roles` derives each kind's grants (read, answer API, governance, release, screening, SCIM,
  administration, worker) from the same constants the start-up checks use, so a contract change moves both.
  `apply` creates or resets a role: login without superuser, bypass-RLS, create-db or create-role; everything revoked,
  then exactly the plan; worker roles get their own org-fenced policy. Synthetic staging uses it.
- `verify` logs in as the role, refuses privileged flags, runs that role's own start-up check, then — read-only,
  under a random organization — counts rows in every table with `organization_id` it can read; any row fails.
- On AWS the migration task, after migrating and under the release lock, provisions every role in `role_passwords`
  from its secret in one transaction and verifies each; it refuses to start without valid passwords (five core roles,
  optional ones by name, ≥ 24 characters, all different). The evidence (roles, checks, counts; no secrets) goes to
  its log. `admin provision-roles` / `verify-roles` do the same where the database is reachable.

**Consequences.** The migration secret holds every role's password; it was already the most privileged secret
(database administrator). Lane secrets must carry the same values; a mismatch fails that lane at start-up, closed.
The cross-tenant probe only means something once another organization's rows exist, so activation re-runs the task
after the first data load. Identity-scope denials inside an organization are not exercised; they stay a manual step.

**Rejected.** A bastion host or SSM tunnel for an operator CLI (more standing access to the database). Separate
hand-written grant files (the drift this removes).
