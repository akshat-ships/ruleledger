# ADR-117: "Send to Ruleledger" from any Teams message

Status: accepted (M44, 2026-12-16)

## Context

Most rule changes are agreed in chats nobody connects as a source: a group chat with a client, a one-to-one with a
manager, a thread in a channel the team never wired up. Watching all of them is neither possible nor wanted. The
cheapest, cleanest input is a person who saw the change and says so at that moment: almost no noise, no tenant-wide
permission, and the context of who said what and when.

## Decision

- The Teams app package declares a message action, **Send to Ruleledger** (`composeExtensions`, `context: message`,
  a static optional note "What does it change?"). It works in one-to-one chats, group chats and channels of our
  tenant; every other bot interaction keeps its existing limits.
- The endpoint verifies the Bot Connector token as for every activity, maps the person through their linked identity,
  strips the message's HTML and keeps its text (up to 4,000 characters), the author's display name and the time; the
  note follows as a reply, so triage reads the message with its explanation as context.
- It becomes a `forwarded_message` submission, beside expert replies and know-how (ADR-072): the process owner takes it
  in through the ordinary quarantine path (screening, triage, extraction, review policy, publication) or marks it not
  needed. Nothing forwarded changes knowledge by itself; this is the same rule as for an expert's reply.
- The submission ID derives from the Teams activity ID, so a resent action creates nothing new.
- The reply is a small Teams dialog in the HTTP response; nothing is posted in the conversation. Failures name the
  reason (not linked, no text, too long) without echoing content; content is never logged.
- The app's icons and accent colour now use the Switch identity (navy, the switch mark, the signal dot).

## Consequences

- The person forwarding can share a message written by someone else; it reaches only the process owner, and once
  taken in, only the people the upload's audience allows (ADR-099).
- Attachments and images in the message are not sent yet; the person is told so.
- Needs the app installed for the person (personal scope) and their Teams account linked; not run against a real
  tenant yet.
