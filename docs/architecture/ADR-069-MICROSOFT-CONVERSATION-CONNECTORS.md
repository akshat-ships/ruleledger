# ADR-069 — Teams channel, meeting transcript and shared-mailbox connectors

Communications reached Ruleledger only as uploaded exports. These adapters bring them in live through Microsoft Graph, under the same contract as the drive connector (ADR on connector sync): authoritative snapshots, continuations confined to the selected collection, content re-checked after download, and grants only from an independent effective-access proof. Triage (ADR-068) then decides what extraction may read.

| Provider | Collection | Resource | Payload | Access proof |
|---|---|---|---|---|
| `microsoft-teams-channel` | one channel of one team | a thread (root post + replies) | chat export JSON (id, time, sender name, body only) | each consenting pilot employee can read the post with their own delegated token |
| `microsoft-teams-transcripts` | meetings organized by one user | one transcript | WebVTT | the organizer only, when an approved, consenting employee |
| `microsoft-mailbox` | one folder of one mailbox | one message | MIME (`message/rfc822`) | each consenting employee can read the message with their own delegated token |

**Why these choices**
- Teams APIs are no longer metered (since 25 August 2025), so no payment model is configured. Channel delta returns root posts only and about eight months of history, and Microsoft does not document whether a new reply resurfaces its root, so threads are refreshed through the scheduler's existing refresh of known resources.
- Microsoft offers no delegated access to transcripts, so per-employee checks are impossible; granting only the organizer is conservative. Wider access (attendees) needs a separate attendance proof.
- Mail is taken as MIME so triage keeps `Authentication-Results` (spoof detection).
- `ScopedGraphReader` allows only the adapter's own Graph path prefixes, refuses dot segments and encoded separators, follows no redirects, and asks Graph for small pages (`Prefer: odata.maxpagesize`). Every resource is fetched twice around the download (etag/changeKey) and rejected if it changed.
- Collection identifiers keep the onboarding alphabet with a reversible `!` escape (`19:…@thread.tacv2` → `19!c…!athread.tacv2`). Onboarding requests now record their provider (migration 0050); an activation must carry its request's provider.

**Tenant setup each customer admin must do (pilot checklist)**
- Teams channel: application `ChannelMessage.Read.All`, or resource-specific consent for the one team; delegated read for the pilot employees.
- Transcripts: application `OnlineMeetingTranscript.Read.All`, Graph API access to transcripts enabled in the Teams admin settings (otherwise `403 GraphAccessToTranscriptsDisabled`), and any access policy Microsoft requires since its July 2026 changes.
- Mailbox: application `Mail.Read` scoped with Exchange RBAC for Applications to the one shared mailbox (not tenant-wide); delegated `Mail.Read.Shared` for pilot employees.

**Not verified against a real tenant** (no tenant available): the exact transcript delta link shape (continuations are accepted on the organizer's own `getAllTranscripts` path as returned), reply resurfacing in channel delta, and delegated reads of channel posts for every channel type. Each failure mode is conservative: fewer grants or a degraded connection, never broader access.

Not included: Teams chats (1:1/group), Slack, meeting recordings, attachments inside Teams posts or e-mails, and change-notification subscriptions (polling with delta only).
