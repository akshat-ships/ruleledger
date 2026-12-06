# ADR-097: Teams channels by membership

Status: accepted (M17, 2026-12-06). Supersedes ADR-019's five-person delegated model for Teams channels only.

## Context

Every Microsoft source used the delegated pilot model (ADR-019, ADR-047): at most five named people each sign in
and consent, the connector proves access with each one's own token, and only those people are ever granted. That
was a deliberate least-privilege choice for SharePoint and mailboxes, whose sharing is hard to reason about. For
the main source of rule changes, a Teams channel, it makes the product unusable: a 20-person AP team cannot see
rules agreed in its own channel. The consent screen the model needs was also never built in the web app, and the
consent API was never mounted by a runtime.

## Decision

- A Teams channel connection may be **activated by membership**. The Teams app reads the channel's messages and its
  members with its own application token, from resource-specific consent the team owner grants when adding the
  app (`ChannelMessage.Read.Group`, now also `ChannelMember.Read.Group`). No tenant-wide Graph permission.
- The audience of every thread is the channel's current members **in the connection's tenant**, matched by Entra
  object ID through the existing identity bindings (the `oid` people sign in with). Guests from other tenants,
  shared-channel participants and non-user members are never granted. A member who is not a Ruleledger person gets
  nothing.
- Membership is re-read at most every five minutes per adapter; the scheduler's access refresh re-grants or revokes
  each thread, so leaving the channel removes access at the next refresh. Losing the app (403/404) revokes the
  connection's access as before; throttling backs off.
- Activation is an administrator command (`activate-teams-channel`), after the usual owner request and approval by
  a different administrator. It verifies, with the app's token, that the channel is visible, is standard or private
  (shared refused), has members in the tenant, and that messages can be read.
- Database: a Teams channel activation may have no consent broker (migration 0068); every other Microsoft collection
  still requires one.

## Consequences

- Teams-sourced rules reach the whole channel; no per-person sign-in.
- Trust moves from "each person proved they can read this message" to "Microsoft says this person is a member of
  the channel". For standard and private channels that is the same audience Teams itself shows.
- Mailboxes, SharePoint libraries and transcripts stay on the five-person model; the consent screen for them is not
  built. Their scaling needs its own design (e.g. mailbox delegates, site groups).
- Like Slack and every other connector, a deployment runtime must construct the worker's adapter factory
  (`TeamsMembershipFactory` with an `EntraApplicationToken`); none is wired yet (deployment work is separate).
- Not verified against a real tenant: the exact shape of the channel members response for standard channels is
  from Microsoft's documentation; activation fails loudly if it differs.
