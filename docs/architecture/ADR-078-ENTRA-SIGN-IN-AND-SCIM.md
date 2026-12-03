# ADR-078 — Entra ID sign-in, SCIM provisioning and roles from groups

First part of M8 (enterprise identity). Setup steps: `docs/operations/IDENTITY_SETUP.md`.

**One identifier for a person: the Entra object ID.** The API now accepts Entra v2.0 access tokens for one
tenant (issuer `…/<tenant>/v2.0`, audience the API's client ID, `tid`, `ver` 2.0, RS256 with a key from the
tenant's published key set) and requires the configured delegated scope in `scp`, which also refuses app-only
tokens (they carry `roles`). The person is the `oid` claim, not the per-application `sub`, because `oid` is what
SCIM sends as `externalId` (once mapped) and what Teams sends as `aadObjectId`. Keys are cached, refreshed daily
and on an unknown key at most every 5 minutes. This replaces the pinned-key verifier only when the tenant is
configured; pinned keys remain for staging and tests. It also resolves the earlier `typ: at+jwt` mismatch: Entra
tokens are verified by issuer, audience, version and scope rather than the `typ` header.

**SCIM 2.0 for Entra provisioning** (`/scim/v2`): Users and Groups with the operations Entra uses (filter by
`userName`/`externalId`/`displayName` with `eq`, POST, GET, PATCH including Entra's string booleans, PUT, DELETE),
plus ServiceProviderConfig and ResourceTypes. Authenticated by the provisioning secret; only its SHA-256 is
configured and it is compared in constant time. Errors use the SCIM error schema and never echo submitted values.
`externalId` must be the object ID, so a tenant that forgot the mapping fails loudly instead of creating people
who can never sign in.

**What a provisioned user gets.** A principal with a readable, permanent ID (the part of the user name before
`@`, made unique), active only while the user is active; identity bindings for the object ID under the Entra
issuer and the Teams issuer; email and Teams contacts; and workspace memberships from groups. Deleting a user
retires the record and the principal (never deleted) and removes their group memberships; provisioning them again
revives the same principal. Everything is recorded in a new organization-level `identity_audit`.

**Roles come from groups, mapped by an administrator.** `group_role_mappings` (set with `ruleledger.admin
map-group`, not by Entra and not by workspace owners) give a group's members a role in a workspace; the highest
mapped role wins; leaving every mapped group, unmapping or deleting a group removes the membership. Workspaces
with no mapping keep hand-managed memberships, so adoption can be gradual.

**Least privilege.** A dedicated SCIM database role may create and retire people, bindings, contacts, memberships
and SCIM records, and delete only group-membership links. It cannot read or change knowledge, answers or
evidence, set role mappings, or delete people or audit entries; a startup check refuses a role with more. The new
write policies on `principals`, `identity_bindings` and `workspace_memberships` apply only to members of the NOLOGIN
group role `ruleledger_provisioning`, granted to the SCIM role alone. A first version applied them to every role,
which let the governance role run a no-op update on `principals`; an existing test that forbids any such update
caught it.

**Sessions.** The web app keeps its 8-hour server-side session; when the API token can no longer be refreshed, the
next API call sends the person to sign in and back to the same page, and the account menu has Sign out. A
deactivated person loses access at the next request after SCIM syncs.

Not included: SAML (OIDC covers Entra; SAML is for other identity providers if a buyer needs it), multiple tenants
per organization, nested groups (Entra provisions direct members), and immediate session revocation without SCIM
(Entra's own "revoke sessions" covers that).
