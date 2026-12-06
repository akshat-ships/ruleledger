# ADR-101: Organization administration in the app

Status: accepted (M23, 2026-12-06)

## Context

Suspending a person, linking Teams or Slack accounts, mapping Entra groups to roles, setting retention and checking
service health were command-line only, run by the operator with the database owner connection. A customer's IT or
security team could not do them without the operator, and an urgent suspension waited on a person with database
access.

## Decision

- A new tier, organization administrator, in `organization_admins` (RLS-fenced). Administrators are granted and
  revoked only from the command line (`grant-admin`, `revoke-admin`), so the app cannot create one. Being a workspace
  owner is not enough.
- The app's Administration page (shown only to administrators) covers: people with their status, roles and linked
  accounts; suspend with a reason and reference, lift; link, move and unlink Teams and Slack accounts; Entra group to
  workspace role mappings (members re-synced at once); retention periods; service health counts.
- Each action calls the same audited function the command line uses. The acting administrator is resolved from the
  verified sign-in, never taken from the request.
- Administrators cannot suspend themselves or another administrator in the app; that stays with the operator, so one
  compromised administrator account cannot lock out the others.
- `/v1/admin/...` has its own database role: exact columns for every write, column-level reads for the operations
  counts (status and time columns only, never question or rule text), row security on, no DELETE, and membership of
  `ruleledger_provisioning` (whose policies alone allow writes to people, bindings and memberships). The API refuses
  to start with a role that does not match.
- The web proxy passes `/v1/admin/...` in addition to the configured workspace's paths; the API checks the
  administrator on every call.

## Not in the app

- Purging a source and erasing a person: irreversible, need two named people and object-store delete rights. They
  stay on the command line.
- Applying retention: the operator's scheduled `apply-retention` job removes data; the app sets the periods.
- Activating connectors and audit-log export with chain verification remain operator steps.

## Consequences

- An administrator can cut someone off in seconds from a browser, and every action is in the identity audit.
- Deployments must create the administration database role and set `RULELEDGER_ADMINISTRATION_DATABASE_URL`;
  without it the page reports administrators only and the routes are absent.
