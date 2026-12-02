# ADR-071 — Notification delivery over e-mail and Teams, with a daily digest

ADR-070 queued notifications with permission checks; this adds the channels.

**No rule text leaves the app.** An e-mail is forwarded and archived, and Teams keeps its activity feed, so neither can be withdrawn when someone's access is revoked later. A notification therefore says only which topic changed, whether it is new or changed, from when, whether it is high-risk (please acknowledge) and whether the person's recent answer relied on the earlier rule, with a link to `/changes/{id}`, where the text is shown after a live permission check. Subjects are stripped of line breaks; links must be https.

**Channels.**
- E-mail through Amazon SES v2 (plain text), matching the AWS deployment; injected client, disabled by default.
- Teams through Graph `sendActivityNotification` to the recipient's Entra object ID. The `ruleChanged` activity type must be declared in the Ruleledger Teams app manifest and the app installed for the user, so this channel is switched on with the Teams app in M7. Least-privileged application permission: `TeamsActivity.Send.User` (resource-specific consent). Preview text is cut to 150 characters, which is all Teams shows.

**Who gets what.** Each person chooses `immediate`, `daily_digest` or `in_app`, and e-mail or Teams. Contacts (an e-mail address or an Entra object ID) are maintained by owners and audited until SCIM provisioning (M8). Without a contact on the chosen channel, a notification is settled in-app only; nothing is sent outside.

**Digest.** At most one message per person per 23 hours with all their pending notifications (up to 20 listed, then a link), each re-checked for permission at send time; revoked ones are suppressed.

**Worker.** The `deliver` stage runs only when senders and the app URL are configured; otherwise notifications stay in the app. The worker role reads contacts and preferences and may update only `last_digest_at`. Migration 0052.

Not included: document edit drafts and the expert capture loop (M6c), SES bounce and complaint handling, per-workspace time-of-day for digests, Slack.
