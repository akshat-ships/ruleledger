# ADR-094: Requesting and watching connections from the app

Status: accepted (M14, 2026-12-05)

## Context

Connections (Teams channels, mailboxes, libraries, transcripts, Slack channels) could only be requested through the
API with an encoded collection identifier nobody can type, and their health was a JSON endpoint. Owners could not
connect the place where their team agrees changes without an engineer.

## Decision

- Owners request a connection under Sources → Connections, **from the link they already have**: Teams "Get link to
  channel" (`teams.microsoft.com/l/channel/<19:…>/…?groupId=<team>`), or the Slack web address
  (`app.slack.com/client/T…/C…`). Other kinds take the identifier an administrator gives them. The link is turned
  into the canonical collection in code and filed as the same request as before; wrong links get guidance, not
  an echo of what was pasted.
- Each request carries a name the owner chooses (`label`, migration 0065).
- One list shows every request with its status (waiting for an administrator, approved, live, live with problems,
  not approved), and for live ones the number of threads or items, when it was last checked, failed attempts with
  a plain reason (throttled, provider refused) and when it retries. No content, cursors or credentials.
- Configured connector administrators see their approval queue on the same page and must tick the three checks
  (least-privilege access, right collection, people mapped) before Approve is enabled; the API already required
  the same three statements.

## Consequences

- Activation still happens outside the app (Microsoft consent broker; `activate-slack`), by design.
- Mailbox, library and transcript identifiers still need an administrator.
