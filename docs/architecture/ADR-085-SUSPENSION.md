# ADR-085 — Immediate suspension of one person

Found while writing the incident runbook (ADR-084): the only way to cut someone off was deactivating them in Entra
and waiting for the next provisioning cycle, and a direct database change would be undone by the next SCIM sync.

**Decision.** `admin suspend-person` turns off, in one transaction, the person, every identity link (Entra sign-in
under both issuers, Teams, agent API) and every workspace membership, and records a suspension (migration 0057) with
what was active before. Each of those already ends access on every path; suspension is now its own row in the access
matrix's "when access ends" table, checked on all ten paths. SCIM provisioning treats a suspended person as inactive,
so Entra cannot re-enable them. `admin lift-suspension` restores exactly what was active before, unless Entra has
deactivated or deleted the person meanwhile, in which case they stay inactive. Both are recorded in identity audit.

The SCIM role needs read access to the new table. Its start-up check now also refuses a role that cannot read every
table it needs, so an upgrade that misses the grant fails clearly instead of on every sync.

**Limits.** Administrator CLI only (no API or screen yet). Lifting restores the memberships recorded at suspension;
group membership changes made in Entra during the suspension apply on the person's next SCIM update.
