# ADR-090: Teams in team scope: channel messages as fetch signals, approvals in the chat

Status: accepted (M10e, 2026-12-05)

## Context

Rule changes at the case company are agreed in Teams channels. The channel connector polls (delta every minute for
new posts; a known thread is re-read only when it is the oldest one due, five minutes at best), so a change said
as a reply in an existing thread could wait a long time. Graph change notifications need a subscription renewed at
most every hour and a public notification endpoint per resource. Approvers also had to leave Teams to vote.

## Decision

- The bot is installable in teams and asks for resource-specific consent **ChannelMessage.Read.Group**, granted by
  the team owner. Microsoft then delivers every message in the team's standard channels to the bot.
- **A channel message is only a signal.** The bot keeps nothing from it, not even in logs. If the channel is
  connected as a source, a reply marks its thread to be refreshed first and moves the next refresh to now; a new
  post (or a reply to a thread the connector has not seen) moves the next delta sync to now. Signals only make
  work earlier, never later, and do not override a throttling block. The thread is then fetched through Graph
  with the connector's existing access proof, so who may read it is decided exactly as before.
- The bot never answers in a channel; a mention gets a pointer to the private chat.
- **Approval cards.** When someone chats with the bot one-to-one, the chat's address is kept (their own row,
  the same per-person fence as reply targets; only for linked workspace members). Approval alerts for people whose
  channel is Teams go to that chat as a card. With full detail the card shows the change and Approve / Reject with
  a required reason; it carries a marker of the version shown, and a vote is refused if the change has changed
  since. With link detail there is no rule text and no buttons.
- The governance role may now move a connection's next run earlier and mark a thread for refresh (two schedule
  columns and one resource column); the answer role may record its caller's own chat address.

## Consequences

- Latency from a channel message to an extraction proposal is now about one worker pass plus extraction, instead
  of up to the polling interval or longer. To be measured against a real tenant.
- Private and shared channels are not covered (Microsoft's delivery to bots there is unreliable); they remain
  polled if connected.
- Not built: Slack Events API (same signal design applies), group chats (ChatMessage.Read.Chat).
