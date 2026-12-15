# ADR-113 — People from Microsoft Entra by directory sync

M37.

**Context.** People reached Ruleledger only through SCIM, which Entra pushes to a public endpoint. A staging window's
public entry is locked to a few addresses, so Entra's provisioning service cannot reach it; the first owner was the
only person, shown by an Entra object ID. Departments, job titles and managers were dropped even when SCIM sent them,
so nothing could route reviewers or approvals by organisation structure. The product decision is that structure comes
only from Entra: Ruleledger must not become a second place where departments are managed.

**Decision.**

- The API reads the tenant with an application token (`User.Read.All`, `GroupMember.Read.All`, granted once by a
  tenant administrator) through `ingestion.entra_directory`: every member account with department, job title, enabled
  state and manager, and the members (transitive) of the groups an administrator chose. Guests and `#EXT#` accounts are
  left out. Continuations must stay on the same Graph path; sizes are capped (60,000 people, 20,000 per group).
- It writes the same records SCIM writes (`scim_users` with `source='directory'`, new department, job title and
  manager columns; `scim_groups`), through the SCIM database role, then runs the existing `sync_user` for each changed
  person. Bindings, contacts, workspace roles from group mappings, suspension and erasure keep one implementation.
- Microsoft is read before any transaction opens; changes land in one transaction under an advisory lock. Each run is
  recorded (`directory_sync_runs`: counts, and a fixed reason on failure). A sync that reads nobody, or would retire
  more than half of more than ten people, stops and changes nothing.
- People SCIM already manages are left to SCIM. The deployment's first owner keeps their principal: the directory
  record attaches to the existing Entra binding.
- Administrators (Administration → Directory) see the last syncs, health counts (no department, manager or email),
  departments, a paged people search, start a sync, and choose groups to bring in (`directory_groups`, written by the
  administration role). The API syncs on its own every `directory_sync_minutes` (staging: 60).

**Consequences.** Names, departments and managers are available for pickers, scoped lists and structure-aware
approval chains (M38). Nothing is edited in Ruleledger: gaps are fixed in Entra and arrive at the next sync. The app
secret lives in the API's runtime secret, like the web app's. A schedule in the API process runs once per API
instance; overlapping runs are refused by the sync itself.

**Rejected.** Opening the staging entry to Entra's provisioning ranges (wide, and only for staging). Managing
departments in Ruleledger (the product decision). Syncing every group in the tenant (thousands; only chosen groups
matter for roles). Delta queries (simpler full reads first; delta when tenants are large enough to need it).
