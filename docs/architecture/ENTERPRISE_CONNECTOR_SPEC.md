# Enterprise connectors and embedded assistants — design specification

Proposed v1 | Companion to ENTERPRISE_PRODUCT_BLUEPRINT.md and ENTERPRISE_REQUIREMENTS_V1.md. No application implementation or external connections are authorized by this document. The first pilot uses one customer-selected suite; Microsoft-first is the reference design.

## 1. Product boundary

Connectors discover and synchronize authorized content. Interactive assistants answer explicitly requested questions and collect intentional submissions. Background communication capture monitors only approved resources; it is not indiscriminate employee surveillance. Meeting ingestion reads authorized existing transcripts first. An installation or OAuth grant does not itself grant permission to publish knowledge or disclose source material to others.

## 2. Component map

| Component | Responsibility | Existing assets |
|---|---|---|
| Connection management | Consent, scope, resource mapping, health, revocation | New |
| Provider adapters | Discover, enumerate, fetch, watch, reconcile | Earlier repo watcher/email/Teams patterns |
| Event inbox | Durable notification receipt, deduplication, dispatch | Existing job store and worker as foundation |
| Resource registry | Stable identity, revision, ACL, checkpoint, tombstone | New; preserve current episodes |
| Evidence processing | Canonical blocks, triage, parsing and extraction | Existing app/ingest and app/graph |
| Publication | Review, atomic temporal updates, recall | Existing app/govern and app/distribute |
| Assistant gateway | Verified platform identity, commands, private answers, feedback | Existing answer API and Teams JSON format |
| Delivery outbox | Retryable, authorized notifications and receipts | Existing distribution logic |

```mermaid
flowchart TD
 A["Approved sources"] --> B["Provider adapters"]
 B --> C["Durable event inbox"]
 C --> D["Resource and permission reconciliation"]
 D --> E["Evidence processing"]
 E --> F["Candidate knowledge"]
 F --> G["Owner review"]
 G --> H[("Published temporal graph")]
 H --> I["Notification outbox"]
 H --> J["Authorized answer service"]
 J --> K["Web and embedded assistants"]
```

## 3. Adapter contract

Logical operations (language-independent specification): discover authorized resource metadata; validate selected scopes; start backfill; enumerate incremental changes using opaque cursor; fetch current resource revision; retrieve effective permissions; create/renew/remove subscription where supported; reconcile snapshot; revoke and report health. Return typed success, retryable error, access revoked, unsupported capability or permanent failure. Adapter capabilities explicitly list whether version history, permission inheritance, deletion, edits, replies, transcript attribution and notifications are supported. Unsupported functionality must not be represented as authoritative data.

Canonical event fields: organisation ID, connection ID, provider, resource kind, provider resource ID, parent ID, provider version or revision token, provider event ID if stable, change kind, source occurrence time, observed time, correlation ID, payload reference, attempt and schema version. Treat provider payloads as untrusted evidence. Credentials remain in approved secret storage; never in event payloads or job logs.

Resource identity is independent of content hash: identical bytes in distinct documents may have different owners, scopes, dates and access permissions. Keep independent provenance and authorization; physical blob dedupe only within an approved boundary. Maintain resource, revision, ACL snapshot and workspace assignments separately. Do not infer permissions from document contents.

## 4. Connection lifecycle and admin UX

1. Admin chooses provider; application explains requested permissions and supported scope.
2. Customer approves identity-provider registration/consent; connection secret references are recorded.
3. Discover eligible sites, folders, channels or mailboxes. Admin selects resources and workspaces, owners and retention policy.
4. Validate connectivity, permissions and expected backfill; show estimated objects/bytes and AI review volume before starting large imports.
5. Backfill in bounded batches, show progress, failures and review count. Enable incrementals without losing changes during import.
6. Show last successful sync, last ACL refresh, lag, subscription status, throttling, errors, next retry and backlog. Pause content sync while retaining revocation processing where supported.
7. Disconnect: stop subscriptions and new content access, invalidate cached grants, restrict existing derived data immediately; apply approved retention/deletion workflow and record audit history.

Connection statuses: draft, awaiting consent, validating, backfilling, healthy, degraded, paused, access-revoked, disconnected. Scope changes require explicit admin approval and an audited revalidation. A connection cannot broaden its scope automatically.

## 5. Reliable synchronization

- Acknowledge valid provider notifications after durable receipt, not after model processing. Apply provider verification and replay protections, limit payload sizes, reject unknown connections.
- Treat notifications as change hints; reconcile provider state via supported delta/change APIs. Persist opaque provider cursors after event records and continuation are durable. Checkpoint scope and generation per resource collection, not globally.
- Serialize conflicting work per resource or use compare-and-set revision fencing. Duplicate, delayed and reordered notifications must converge to current provider state. Never let an older fetch overwrite a newer ACL or revision.
- Backfill, incremental sync and reconciliation use separate bounded work queues. Reserve capacity for revocations and employee questions during import bursts. Process permission changes before publishing content when state is uncertain.
- Handle rate limits with provider retry guidance, per-connection quotas, jitter and bounded retries; expired cursor triggers controlled reconciliation, not blind reset. Failed tasks enter visible dead-letter state; retry is idempotent.
- Renewable subscriptions are scheduled per provider's current resource-specific limits. If webhook delivery fails, reconciliation recovers changes; do not claim immediate knowledge freshness during an outage.
- Never equate technical retrieval failure with business supersession. Source deletion/loss of access denies retrieval and triggers owner review of dependent knowledge; approved retention/legal deletion determines whether evidence can be retained. History never bypasses present authorization.

## 6. Provider implementation matrix

| Provider | Input and change mechanism | Important limits | Wave |
|---|---|---|---|
| Upload/API | Authenticated submission, version declaration, upload status | Owner and ACL mandatory | 0 |
| SharePoint/OneDrive | Microsoft Graph selected sites, drive delta, notifications, permissions | Tenant consent, inherited ACL and shared resources | 1 |
| Teams | Selected channel message changes, thread revisions, separately installed interactive app | App installation and capture grants distinct; membership and subscription renewal | 1 |
| Teams meetings | Authorized transcript artifacts and notifications | Tenant settings, meeting types, consent and availability | 1b |
| Google Drive | Drive changes cursor per user/shared drive, watch notifications | Shared drive and inherited permission reconciliation | 2 |
| Slack | Workspace app, scoped events and authorized history/replies | Membership, commercial app review, history rate limits | 2 |
| Outlook | Selected mailboxes/folders, Graph incremental sync | Approved mailbox scope and attachments | 3 |
| Gmail | Approved labels/mailboxes, watch notifications and history | Pub/Sub delivery, watch renewal, invalid history recovery | 3 |
| Confluence/Notion | Authorized pages/spaces and supported change APIs | Permission inheritance and provider capability review | 3 |
| Google Meet/Zoom | Approved existing artifacts | Transcript availability, platform rights and consent | 4 |
| ERP/customer API | Contract-driven read-only integration | Customer-specific mapping and evidence access | 4 |

No claim of integration completeness until sandbox tests pass. Platform API details, scopes, commercial distribution constraints and regional availability must be rechecked at implementation. Microsoft Graph supports subscription renewal and message change notifications; Teams transcript access also depends on tenant settings. Slack commercial app history limits can affect backfill. Google Meet artifacts must be enabled by the meeting participants and accessible to the integration.

## 7. Communication triage and review

Build from current Teams export thread grouping and ingestion triage, but obtain provider IDs, edit/delete state, timestamps and ACLs from live adapters. Process a thread as evidence with message-level locators, not a single undifferentiated chat dump. Filter ordinary chat using deterministic exclusions and lightweight classification; route uncertain relevance to a bounded review sample. Do not answer historical questions again. Use explicit mention/command for live Q&A.

Candidate kinds: existing-rule reference, proposed rule, confirmed official announcement, exception, procedure, tacit practice, knowledge gap, irrelevant. Extract subject, claim, scope, proposed effective time, author, evidence locator, confidence, existing conflicting facts and suggested owner. Unknown date remains unknown, not silently today. A model's classification or speaker attribution never grants approval authority. Chat/meeting claims require authorized review before becoming rules. Instrument candidate yield, false-negative sample rate, review backlog and processing cost.

Review card shows evidence, old/new values, effective dates, scope, conflicting sources, and actions to amend/approve/reject/request clarification. Approvals are authenticated, scoped and idempotent; decisions record the candidate revision and reviewer. If source or candidate changed before approval, revalidate and request fresh confirmation. Publication is transactional; delivery occurs asynchronously via outbox. Review permissions include access to all necessary evidence.

## 8. Embedded assistants

One shared answer service serves web, Teams, Slack and future API consumers. Map verified platform user identity to enterprise principal and workspace membership server-side. Never accept channel IDs or user-supplied display names as proof of authority. Ask, cite, request owner help, flag answer, submit candidate and view history are shared commands. Private by default; channel responses only when audience authorization for all evidence is established. Otherwise provide a private response or safe link requiring reauthentication. No confidential content in wide-channel notification previews.

Use asynchronous answer jobs with progress, expiry and bounded retries. Duplicate interaction events do not create duplicate answers or approvals. On delivery, recheck requester and recipient permissions, including changes while an answer was processing. Source links use authorization-controlled downloads. Delivery failures are visible and retryable without repeating publication. For pilot, no autonomous changes to third-party SOPs, external transactions or messages beyond configured responses/notifications.

## 9. Meeting capture

Prefer provider-produced transcripts. Select meetings by authorized organiser/resource or explicit submission; validate transcript access independently. Record meeting ID, time, message/segment ID, speaker as provided, source link, transcript revision and ACL. Extract decisions and proposals with timestamps; owner confirms authority and effective dates. If transcript absent or consent unavailable, mark unsupported and request approved manual notes. Never silently initiate recording.

For authorized uploaded audio, evaluate earlier repository's faster-whisper and diarization implementations with offline model artifacts, licensing, accuracy and timestamp tests. Track cost per minute and turnaround. Speaker labels are not verified identity. Live media bots are a later separately approved feature, requiring supported platform integration and customer recording policy.

## 10. Acceptance and operational gates

Use synthetic fixtures and authorized test tenants; do not use actual confidential pilot data until security controls pass. Contract tests cover empty and large backfill, duplicates, reorder, restart mid-pagination, expired cursor, pagination failure, transient throttling, revoked consent, edited/deleted source, ACL inheritance changes, shared scope, missing transcript, multiple revisions and simultaneous approval. Measure source-to-detected, detected-to-processed, and approved-to-published separately. Target <=15 minutes connector freshness where supported; report outages and reviewer delay separately. Zero observed unauthorized disclosure in negative authorization tests is mandatory, not a guarantee of absence of defects.

First vertical slice: upload + selected SharePoint library → revision and permissions → canonical blocks → candidate rule → owner review → scoped published fact → verified private Teams answer → old rule notification after change. Then prove restart, deletion and access revocation behavior. Add other integrations only after this contract is stable. Use provider simulators for repeatable CI and separate authorized sandbox acceptance.

## 11. Cost and estimation inputs

Meter each connection's objects scanned, bytes, changed revisions, message events, retained relevant events, transcript minutes, OCR pages, API requests, extraction tokens, reviewer hours and failures. Distinguish first import from ongoing incremental processing; dedupe and relevance filtering reduce work but do not remove reconciliation cost. Provide caps, pause controls and backfill estimate. Model communications by total events screened, not questions alone. Final AWS workload estimates depend on observed rates and customer platform limits.

## Official references

- [Microsoft Graph channel and chat notifications](https://learn.microsoft.com/en-us/graph/teams-changenotifications-chatmessage), [subscription lifecycle](https://learn.microsoft.com/en-us/graph/api/resources/subscription?view=graph-rest-1.0), [drive delta](https://learn.microsoft.com/en-us/graph/api/driveitem-delta), [Teams transcript API and consent](https://learn.microsoft.com/en-us/microsoftteams/platform/graph-api/meeting-transcripts/overview-transcripts).
- [Google Drive changes](https://developers.google.com/workspace/drive/api/guides/about-changes), [Gmail push](https://developers.google.com/workspace/gmail/api/guides/push), [Meet artifacts](https://developers.google.com/workspace/meet/api/guides/artifacts).
- [Slack history](https://docs.slack.dev/reference/methods/conversations.history/), [Slack rate limits](https://docs.slack.dev/apis/web-api/rate-limits).
