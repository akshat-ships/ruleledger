# ADR-093: Slack channels as a connector

Status: accepted (M13, 2026-12-05)

## Context

Some teams agree rule changes in Slack, not Teams. Ruleledger had no Slack connector.

## Decision

- A connection is one channel of one Slack workspace (`T…!!C…`); a resource is one thread (root `ts`), snapshotted
  whole as a chat transcript in the shape the existing parser reads, so triage, extraction, dates and change cases
  work unchanged. Mentions, channel links and URLs are rewritten to readable text; bot and join messages are skipped.
- **Access is the channel's membership**, re-read on every snapshot, as Slack user IDs. Only those an administrator
  has mapped to a person (`identity_bindings`, issuer `urn:ruleledger:slack:<team>`) get access. Unmapped members
  never do.
- **Read-only app.** A bot token with history/read/users scopes; the client allows only read methods and only
  slack.com, with bounded responses.
- **Events are signals**, like the Teams bot: the Events API endpoint verifies Slack's signature (HMAC over the body,
  at most five minutes old), and a message makes the connector fetch that thread now. Nothing from an event is kept.
  The signal code is now shared (`persistence/connector_signals.py`).
- **Onboarding and activation** reuse the owner request and the separate-administrator approval; activation checks
  the token is for the requested Slack workspace and can read the channel, then creates the connection in one
  transaction. Activations of Slack channels carry the Slack workspace instead of a Microsoft tenant and consent
  broker (constraint `connector_activations_provider_binding`).
- Grant creation required a Microsoft per-employee consent for every activated connection; it now requires it only
  for activations that have a consent broker, which every Microsoft activation must (constraint).

## Consequences

- Files in Slack are not read; DMs and group DMs are never read; channels over 1,000 members are refused.
- Untested against a real Slack workspace.
