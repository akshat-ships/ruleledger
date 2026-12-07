# ADR-103: Google Workspace connectors

Status: accepted (M25, 2026-12-06)

## Context

Customers on Google Workspace keep SOPs in shared drives and receive rule changes in shared Gmail accounts.
Ruleledger only connected Microsoft 365 and Slack.

## Decision

- Two providers: `google-drive` (one shared drive) and `gmail-label` (one label of one shared account). Read with
  the deployment's service account using the JWT bearer flow; a separate token per scope, each with one scope.
  Drive needs no delegation (the service account is a Viewer of the shared drive). Gmail and group membership use
  domain-wide delegation limited to `gmail.readonly` and `admin.directory.group.member.readonly`.
- The audience is one Google group, named by an organization administrator (ADR-101) with a written statement,
  in the deployment's Workspace domain. Members are read through the Directory API (active users, nested groups
  included), at most 1000, re-read every five minutes; they become grants only through identity bindings to their
  Google account ID (`https://accounts.google.com`), which administrators link in the app or on the command line.
- Drive: the group must be a member of the shared drive (checked at activation), and each file is granted only when
  its own permission list includes the group. Google-native files are exported to Office formats. First a full
  listing, then the change feed.
- Gmail: messages with the label, then history since the listing; an expired history position lists again. Gmail
  delegation is not visible through any API, so the group rests on the recorded statement.
- Requests, approvals, activation, scheduling, pause, disconnect and "Readable by" are the same as for other
  connectors. The schema requires a domain and group for Google activations and nothing Microsoft or Slack.

## Consequences

- Workspace customers can connect their SOP drives and rule-change mailboxes for a whole team.
- Not verified against a real Workspace domain; unexpected responses fail closed. No runtime wires the factory yet,
  like the other connectors.
