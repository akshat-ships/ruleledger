# ADR-089: Client approvers by single-change link, and approval alerts that are sent

Status: accepted (M10d, 2026-12-05)

## Context

In the case company's chain the client signs off a rule change, but nobody at the client will sign in to our
product. M10c let a chain have a client step, voted by a workspace member, and recorded reminders and escalations
without sending them, so a stuck change was visible only to someone who opened the app.

## Decision

- **Client approvers** are registered by an owner (name, company, e-mail). Each is a principal with a reserved id
  prefix (`rl-client-`) that the database refuses in identity bindings and workspace memberships, so a client
  approver can never sign in or see anything else. Only provisioning (SCIM) creates other principals; one narrow
  policy lets the governance service create these.
- They may appear only in client steps, and never as the person a late step escalates to. A client step decides
  whether they may read the source passages (`share_evidence`, off by default: statement, dates and scope only).
- **Single-change links.** When a client step opens (and again at the reminder), the worker issues a link for that
  approver, that step and that change, and e-mails it. The token is 256 random bits, stored only as SHA-256,
  used once, revoked when a new one is issued or the approver is removed, and expires a week after the step's
  deadline (at least three days). It travels in the URL fragment and the request body, never in a path or query,
  so it does not reach access logs. Every failure about the link answers the same way.
- The client's decision is bound to a digest of what they were shown; an edited change refuses the vote. It is
  recorded like any other vote (`via='link'`), so one rejection rejects, and the final reviewer still publishes.
- **Without e-mail configured**, an owner can get a link and pass it on; such votes are recorded as
  `via='shared_link'` with an audit entry naming the owner.
- **Alerts are delivered.** The worker records opened, reminder and escalation per active step and sends each once:
  approvers who have not voted (and delegates) get it on their chosen channel; in-app-only people get nothing
  outside the app; escalation goes to the step's escalation contact, or else the workspace owners. Messages never
  carry rule text. A failed send is retried on the next pass (a person may then receive it twice; nobody gets none).

## Not done

- Approving by replying to the e-mail. A reply's sender address is easy to forge, so it needs DKIM/SPF results and
  a per-change code; the link already gives one-click approval from the same e-mail.
- Reminders through Teams cards with Approve and Reject buttons (with the Teams bot in team scope).
