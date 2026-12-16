# ADR-115: Sender filters for mailbox connections

Status: accepted (M41, 2026-12-16)

## Context

A shared mailbox folder or a Gmail label holds client mail and everything else: vendors' newsletters, internal
chatter, auto-replies. Reading all of it means more noise for triage, more model cost and more personal data stored
than the rule changes need. Forwarding addresses (ADR-100) already accept only listed sender domains; the two mailbox
connectors had no such filter. Owners asked to track only named clients' mail and filter the rest at the source.

## Decision

- **A list of sender domains per mailbox connection** (`microsoft-mailbox`, `gmail-label`), subdomains included; an
  empty list reads every sender. At most 50 domains, normalised (lower case, no `@`, no trailing dot).
- **Set with the request**, so the very first sync is already filtered, and changed afterwards by owners
  (Sources → Connections). One row per request in `connection_sender_filters`, updated in place and never deleted;
  every change is in the governance audit with the list before and after.
- **Enforced in the connector, before download.** The Exchange adapter reads only the message's `from` field
  (`$select=id,from`) and the Gmail adapter only its From header (`format=metadata`); the message itself is fetched only
  when the sender's domain is listed. Mail from anyone else is never downloaded or stored. Without a filter the
  adapters make no extra calls.
- **The filter narrows; it never widens.** The folder or label is still what the administrator approved, so owners
  can change the list without a new approval: the most it can do is return to reading the approved folder in full.
- **Narrowing applies to what was already read.** A message from a domain taken off the list is retired at the next
  refresh, exactly like a message moved out of the folder, so rules quoting it stop being answered. The screen warns
  before saving; saving moves the next sync and refresh to now.
- **Not authentication.** The From header is what the sender wrote. A forged From on a listed domain passes this
  filter; triage's rules still label mail that failed DMARC as a spoof, and spoofs are never extracted (ADR-068).
- **Least privilege.** The governance role may insert and update the filter's own columns only; the worker may only
  read it. The API's request body now also accepts the two Google kinds the screen already offered.

## Consequences

- An owner can point Ruleledger at a busy shared inbox and read only the clients that matter.
- One extra, small Graph or Gmail call per message when a filter is set.
- Mail with no single parseable From address is treated as not listed.
- Not verified against a real tenant or Workspace domain yet (fails closed: a malformed answer reads nothing).
