# ADR-102: Shared mailboxes and SharePoint libraries for whole teams

Status: accepted (M24, 2026-12-06)

## Context

Mailbox and SharePoint connections proved access per person with each person's delegated token, capped at five
consenting people (ADR-019, ADR-047). Real teams are larger. Teams channels moved to membership in M17, but
Microsoft Graph exposes neither Exchange mailbox permissions (Full Access) nor the members of SharePoint site groups,
so the same per-resource proof is not available for mailboxes and libraries.

## Decision

- An activation may name a **readers group** (an Entra group) instead of a consent broker registration; the schema
  allows exactly one of the two for `microsoft-mailbox` and `microsoft-drive` (migration 0074).
- Only an organization administrator (ADR-101) can name it, with a written statement of why that group may read the
  collection; both are audited. The request still needs an owner and a different approver.
- The app reads the group's transitive user members with its own token (`GroupMember.Read.All`), at most 1000,
  re-read every five minutes; grants follow membership through the scheduler's access refresh. Object IDs map to
  people only through identity bindings.
- A library must be a document library owned by the readers group (`drive.owner.group`), checked at activation and
  for every file. A file is granted only if at least one of its permissions is inherited; files with unique
  permissions are withheld.
- Content is read with application permissions limited to the one mailbox (Exchange RBAC for Applications) or the
  one site (`Sites.Selected`).
- Owners see who can read each live connection ("Members of AP Team", "Channel members", "People who consented
  individually").

## Consequences

- A whole AP team can get answers from its shared mailbox and its team library without individual sign-ins.
- Correctness rests partly on the administrator's statement (mailbox Full Access, library-level permissions), which
  Ruleledger cannot verify; it is recorded and shown.
- Not verified against a real tenant; the unverified checks fail closed. No runtime wires the factory yet.
