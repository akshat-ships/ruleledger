# Progress log

One entry per merged module of the complete product plan (docs/product/COMPLETE_PRODUCT_PLAN.md): what was built, test evidence, open issues.

## 2026-12-01 — Plan and M2 foundation: authority resolution (branch `migrate/authority-resolution`)

- Ported MVP authority resolution and value comparison with their tests (ADR-054). Migration 0037 adds candidate/version `kind` and `typed_value`, source `status`, and `knowledge_conflicts`.
- Reviewer previews include a deterministic recommendation bound into the decision digest; decisions close the conflicts they saw; owners list, flag and decide conflicts under evidence access checks.
- Evidence: 190 tests pass against PostgreSQL 16 with pgvector (2 skipped); dependency-free run passes.
- Open: model-assisted comparison, background scan, corroboration attachment, practice tips as linked claims, HTTP routes for conflicts (all M2).
- Note: local `main` on the founder's laptop was at the bootstrap commit; branches are cut from `origin/main` (82f147f).

## 2026-12-01 — M1a redaction (branch `m1/redaction`)

- Ported MVP redaction with Aadhaar (Verhoeff) and card (Luhn) detection (ADR-055). Enforced at the Bedrock text and embedding adapters; extraction redacts its input and maps quotes back to the exact source, so evidence checks are unchanged. Prompt version `proposal-v2`.
- Evidence: 7 new tests; full suite 169 pass against PostgreSQL (2 skipped).
- Open: names/addresses are not detected (pattern redaction is not full DLP); vision inputs need a separate policy.

## 2026-12-01 — M1b communication formats (branch `m1/communication-formats`, stacked on `m1/redaction`)

- HTML, e-mail, WebVTT/SRT transcripts and Teams `chatMessage` exports parse into canonical blocks with citation-grade locators (ADR-056). Admitted through the reviewed binary quarantine with per-format content signatures; migration 0038.
- Fixed during porting: WebVTT header was counted as cue 1, shifting every transcript citation by one.
- Evidence: 8 new parser tests, 1 new frontend test (11/11); full suite 179 pass against PostgreSQL (2 skipped).
- Open: triage of chat/meeting content (M5), live Graph and mailbox connectors (M5), attachment extraction as separate revisions.
- Merge order: `m1/redaction` → `m1/communication-formats`; `migrate/authority-resolution` is independent (migrations 0037 and 0038 do not overlap).

## 2026-12-01 — M1c document structure and M1d metadata + versions (branch `m1/metadata-versions`, includes the structure commit)

- Every canonical block carries a heading level and section path from format headings (Word, Markdown, HTML, slide titles) or numbering; extraction gets the section as context (`proposal-v3`); `citation_label` renders "§5.2 Price tolerance" (ADR-057, migration 0039).
- Parse-time metadata with the locator each field came from; supersession proposals between sources by reference code or title + version/date; owner acceptance marks the older source superseded and feeds authority resolution (ADR-058, migration 0040). Also fixed: the governance role could not write `source_authority`.
- Evidence: 19 new tests; full suite 224 pass against PostgreSQL (2 skipped); dependency-free run and frontend (13/13) pass.
- Open: PDFs remain one block per page until a layout-aware PDF tier; retiring facts removed between versions (M2).

## 2026-12-01 — M2 typed extraction, knowledge scan and corroboration (branch `m2/corroboration`, includes M1c/M1d and M2a/M2b commits)

- Extraction `proposal-v4`: typed value, explicit scope hint and parameter name per item; unsupported items are dropped and counted per run (`rejected_items`) instead of failing the batch; staging a candidate carries the model's typed value unless the owner overrides it (migration 0041).
- Background scan (governance worker lane, every 15 min): rules in force whose every source is superseded, and nearest-neighbour rules with different typed values for the same scope; owner-reviewed, access-checked, idempotent with clearing (ADR-059, migration 0042).
- Corroboration: a same-value candidate attaches its evidence to the current version instead of publishing a duplicate (ADR-060, migration 0043).
- Evidence: full suite 234 pass against PostgreSQL (2 skipped); dependency-free run and frontend (13/13) pass.
- Open: model-judged disagreement for differently worded statements; practice tips as linked claims; HTTP routes and UI for conflicts, findings, proposals and corroboration (M7); retiring facts removed between versions.

## 2026-12-01 — M4a/M4b AP capability and rule lookup (branch `m4/ap-capability`)

- Capability framework and the AP capability: seven calculators ported from the MVP with its boundary tests (18 test groups, no thresholds in code, guard test); per-workspace enablement, owner bindings from parameters to catalog rules, scope- and date-aware rule lookup with access checks and no fallback, calculation log with exact rule versions (ADR-061, migration 0044).
- Fixed: Markdown document titles kept their leading "#".
- Verified: every CI job configuration (offline 259 tests, parsers, publication-db with all five database test files, api-contract, frontend) and the staging bootstrap with restricted roles, including a calculation under the governance role. Found and avoided a row-policy boundary on `source_resources` (service roles only see manual uploads) instead of widening it.
- Open (M4c): question routing and calculator-input extraction, the answer card (rule text, citations with § labels, older versions, as-of, calculation, not-covered route), role routing for escalation.

## 2026-12-01 — M4c answer cards (branch `m4/answer-card`)

- Answer jobs route calculation questions to enabled capabilities (model-proposed, strictly validated), fall back to verified lookup, and store a not-covered card that names the owning role when nothing approved answers (ADR-062, migration 0045).
- Cards: rule text with [n] markers; citations with § label, title, scope, validity; older versions labelled as replaced (never cited as current); calculation working, exception code and next owner.
- Verified: every CI job configuration (offline 265 tests, parsers, publication-db five files, api-contract, frontend 13/13) and the restricted staging worker role running a full routed calculation job ("AP Controller [1][2]").
- Open: asking the user for missing calculator inputs; ERP/invoice context; expert escalation and reply capture (M6); answer-card UI (M7).

## 2026-12-01 — M3a risk-based review policy (branch `m3/review-policy`, on top of `m4/answer-card`)

- Topic risk and topic owners per scope; high-risk topics and non-owner submissions must be approved by a registered owner; AP enables high-risk defaults for bank, payment-term and tax topics; enforced at assignment, bound into the preview digest, re-checked on approval and corroboration (ADR-063, migration 0046).
- Rollout choice: workspaces with no topic owners keep today's behaviour for normal-risk changes, so existing flows do not change until owners configure the policy.
- Verified: every CI job configuration (offline 271 tests, parsers, publication-db six files, api-contract, frontend) and the restricted staging governance role (non-owner assignment refused; topic owner approves).
- Open in M3: entities and aliases (vendors, clients, materials), schema suggestions as catalog proposals, review SLAs/reassignment/audit export.

## 2026-12-01 — M3b entities and aliases (branch `m3/entities`, includes M3a)

- Owner-managed clients, vendors, materials and cost centres with aliases, suffix-insensitive names, duplicate suggestions (never automatic merges), merge and alias removal with history (ADR-064, migration 0047).
- Canonical client names in catalog scopes and rule lookup: aliases reach the client rule; with clients defined, an unknown client is reported instead of silently using the general rule.
- Fixed during the work: similarity missed abbreviations ("Infra" vs "Infrastructure").
- Verified: every CI job configuration (offline 274 tests, parsers, publication-db six files, api-contract, frontend) and restricted staging roles (alias resolution under the governance role; unknown client becomes not-covered under the worker role).
- Open in M3: schema suggestions as catalog proposals; review SLAs, reassignment and audit export.

## 2026-12-01 — M3c review operations and governance audit (branch `m3/review-operations`, on top of `m3/entities`)

- Append-only governance audit written in the same transaction as every administrative change (capabilities, bindings, catalog, authority, conflicts, findings, supersessions, topic risk and owners, entities); a trigger forbids edits and deletes (ADR-065, migration 0048).
- Review targets in working days by risk (1 high, 3 normal, owner-adjustable), an owner queue with due/overdue and policy fit, and an audit export combining governance, review and publication events, itself audited and limit-checked.
- Fixed during the work: audit detail keys could collide with the scope argument (`where` is now positional-only); the governance role needed INSERT on the audit table.
- Verified: every CI job configuration (offline 280 tests, parsers, publication-db eight files, api-contract, frontend 13/13) and restricted staging roles (export under the governance role covers all three streams; that role cannot delete audit rows).
- Open: holidays and per-workspace time zones; reminders and reassignment on overdue (M6).

## 2026-12-01 — M3d catalog suggestions (branch `m3/schema-suggestions`, on top of `m3/review-operations`)

- Unmapped extraction proposals grouped by parameter into owner-only topic/label suggestions with support counts, common scope and existing matches; nothing created automatically (ADR-066).
- Verified: same configurations as M3c, including suggestions under the restricted governance role.
- M3 complete apart from model-assisted naming. Next: M1 layout-aware PDF tier, then M5 intake (triage, Teams, meetings, Outlook).

## 2026-12-02 — M1 layout-aware PDF (branch `m1/pdf-layout`)

- PDFs now yield headings with levels, list items, paragraphs joined across wrapped lines, and table rows (`page:P:line:N`, `page:P:table:T:row:R`) instead of one block per page; headers, footers, page numbers and rotated watermarks are dropped; two-column pages read in order (ADR-067).
- Character positions from pdfminer.six (MIT, added to parser requirements); pypdf kept for strict preflight. Switched after pypdf's visitor misplaced ₹ and kerned punctuation on a real LibreOffice PDF.
- Fixed during the work: a wrapped table row could replace its own first line and lose text; a free-standing dash was joined as a hyphen ("master -never").
- Verified: on the SOP rendered two ways, every text-layer word is present apart from page furniture; all CI job configurations (offline 288 tests, a fresh parser environment from requirements, publication-db, api-contract, frontend); 98 pages in about 4 s.
- Open: OCR/vision tier for scanned PDFs (the 1 MB upload limit also blocks typical scans), ruled-line tables and merged cells, a layout benchmark on third-party PDFs.

## 2026-12-02 — M5a message triage (branch `m5/triage`, on top of `m1/pdf-layout`)

- Communications are split into units (e-mail, chat message with thread context, transcript cue window) and labelled before extraction; only decisions, proposals and practices are extracted (ADR-068, migration 0049).
- Deterministic spoof/auto-reply/courtesy rules first, then one batched, redacted model call; owner relabel (audited) re-queues extraction; questions are logged for owners.
- Fixed during the work: re-extraction duplicated proposals still awaiting the owner; an all-noise revision failed extraction instead of producing an empty run; owner reads needed a lock the governance role must not have.
- Verified (M5 gate on synthetic data): a Teams export and a meeting transcript yield proposals cited to `message:2@…` and `cue:13@00:13:00`; courtesy, lunch, discussion, the question and a spoofed bank-change e-mail never reach the queue, and the spoofed e-mail never reaches any model. All CI job configurations pass (293 tests) and the restricted worker and governance roles were exercised.
- Open: Graph connectors for Teams, meeting transcripts and Outlook; external-sender domain checks; re-triage on prompt changes.

## 2026-12-02 — M5b Microsoft conversation connectors (branch `m5/graph-intake`)

- Live adapters for a Teams channel (threads as chat exports), one organizer's meeting transcripts (WebVTT) and one shared-mailbox folder (MIME), with a path-scoped Graph reader, delegated per-employee access proofs (organizer-only for transcripts) and provider-aware onboarding, activation and runtime factory (ADR-069, migration 0050).
- Fixed during the work: the governance role could not record a request's provider; the thread change check re-read the root post twice.
- Verified with a fake Graph (no network): scope confinement, redirects refused, changed-during-fetch rejection, deletions and folder moves, throttling, revocation, access proofs, deterministic revisions, and that a synced thread and a spoofed mailbox message flow into triage correctly. All CI job configurations pass (301 tests) and the governance role records a Teams request.
- Open: verification against a real Microsoft 365 tenant (transcript delta link, reply resurfacing), attendee access for transcripts, Teams chats, attachments, change notifications.

## 2026-12-02 — M6a change feed, recall and acknowledgements (branch `m6/distribution`)

- Change feed (from → to, effective date, approver, risk), topic subscriptions, answer recall for answers that relied on a changed rule, a notification outbox with send-time permission checks, and acknowledgement reports for owners (ADR-070, migration 0051); worker `distribute` stage.
- Fixed during the work: unsubscribe used DELETE, which the governance role must never have (now deactivation); fan-out locked `publications`, which the worker cannot update (now claim-by-insert).
- Verified (M6 gate): a published change reaches subscribed, authorized users only; a user revoked before fan-out gets nothing and one who left before delivery is suppressed; answers about a past date are not recalled; a failed send stays pending; all CI job configurations (304 tests) and the restricted worker and governance roles.
- Open: Teams and e-mail senders, digest, document edit drafts (M6b); expert capture and escalation loop (M6c).

## 2026-12-02 — M6b notification delivery (branch `m6/delivery`, on top of `m6/distribution`)

- E-mail (Amazon SES) and Teams activity-feed senders, per-person preferences (immediate, daily digest, in-app; e-mail or Teams), owner-maintained audited contacts, a daily digest and a worker `deliver` stage (ADR-071, migration 0052).
- Notifications carry no rule text, only topic, kind, effective date, risk and a link into the permission-checked app.
- Verified: rule text never appears in any sent message; header injection and non-https links refused; people without a contact or in in-app mode are settled in-app only; the digest bundles changes once per day and drops a change whose access was revoked; all CI job configurations (309 tests) and the restricted worker and governance roles, including the digest path.
- Open: Teams channel goes live with the Teams app manifest (M7); SES bounce handling; document edit drafts and expert capture (M6c).

## 2026-12-02 — M6c expert capture and document edit drafts (branch `m6/capture`, on top of `m6/delivery`)

- Expert replies to escalated questions and five-question know-how notes become submissions that an owner accepts into the quarantine upload path or rejects; the asker can follow their question (ADR-072, migration 0053).
- Worker `draft` stage drafts the edit a still-current document needs after one of its rules changed, with model-free checks; owners apply or dismiss drafts (audited); nothing is written to documents.
- Fixed during the work: the figure check counted dates and trailing punctuation as figures, which would have flagged good drafts.
- Verified: a reply goes reply → owner acceptance → screening → second-person review → release → parsing, and triage sees the question as context; nothing is published by a reply; no draft when the document itself was updated; all CI job configurations (314 tests) and the restricted roles.
- M6 complete. Next: M7 interfaces (web app, Teams bot, agent API/MCP).

## 2026-12-02 — M7a knowledge API (branch `m7/api`, on top of `m6/capture`)

- 24 authenticated routes for changes, notifications, subscriptions, preferences, capture, expert replies, submissions, triage, edit drafts, review queue and targets, audit export, topic risk and owners, catalog suggestions and entities; onboarding accepts the conversation providers (ADR-073).
- `docs/api/openapi.json` (55 paths) generated deterministically for the web app's typed client, with a drift test.
- Verified: authentication required, organization from configuration only, unknown fields refused, error mapping without echoing content, existing drive onboarding clients unchanged; all CI job configurations (319 tests).
- Assumption (no answer received): the web app follows the MVP's DESIGN.md (light, rose accent, Hanken Grotesk + Inter + JetBrains Mono).

## 2026-12-02 — M7b web app: shell, Ask and Changes (branch `m7/web`, on top of `m7/api`)

- Next.js 14 app in `web/` to DESIGN.md with bundled fonts; server-side API proxy that keeps tokens off the browser; Entra sign-in through Auth.js; strict security headers; roles from a new `GET /me`; Ask and Changes screens; `GET /notification-preferences` added (ADR-074).
- Fixed during the work: polling stopped immediately after a question was sent (a cancel flag never reset after React's double mount); a calculator's decision was shown twice; the date pill showed both a placeholder and "Today"; the settings panel did not know the current settings.
- Verified: 14 Playwright smoke tests (desktop and mobile) against a synthetic API that requires the proxy's token; production build; token, API-type, type and lint checks; visual review of screenshots; backend suites unchanged.
- Open: remaining screens; accepting Entra `typ: JWT` access tokens safely (M8).

## 2026-12-03 — M7c Review and Capture screens (branch `m7/owner`, on top of `m7/web`)

- Review page (assigned rules and questions; owner tabs for proposals, submissions and deadlines) and Capture page (know-how form and the user's escalated questions); candidate previews now carry the evidence passages so reviewers read the source text (ADR-075).
- Fixed during the work: closing a question reused the answer text as the reason (now its own field); tests read the request log before requests finished; desktop and mobile runs shared the synthetic API's review state (single worker and a reset).
- Verified: 24 Playwright tests (desktop and mobile), production build, token, API-type, type and lint checks, screenshots reviewed; backend 320 tests; restricted-role staging check including the governance role reading passages.
- Open: Sources and Setup screens (M7d); no corroborate route in the API.

## 2026-12-03 — M7d Sources and Setup screens; corroboration (branch `m7/sources`, on top of `m7/owner`)

- Corroboration route and "Confirm it matches" in Review (closes the ADR-075 gap); second-person document checks in Review with a safe download of the original; Sources (documents, message sorting with message text, uploads through screening, review and release, documents to update) and Setup (topic risk and scoped owners, review deadlines, contacts with masked addresses, names and aliases, catalogue suggestions) (ADR-076).
- Fixed during the work: scoped topic ownership was unreachable through the API (string-only `applicability`); the triage view gave owners labels without the messages; Setup had no way to read current settings; the proxy would have corrupted downloaded originals and refused binary uploads; uploads showed raw media types; the no-owner note on high-risk topics described the wrong rule.
- Verified: 42 Playwright tests (desktop and mobile) including byte-exact download through the proxy and body limits per path; production build, token, API-type, type and lint checks; screenshots reviewed; backend 321 tests; restricted-role staging check for the new reads.
- Open: streaming and batch uploads in the new app; passage drawer from Ask.

## 2026-12-03 — M7e Teams bot and agent API (branch `m7/teams`, on top of `m7/sources`)

- Agent API: dual-era MCP server per workspace (2026-07-28 and 2025-11-25/06-18), read-only `search_rules`, `get_rule`, `list_rule_changes` under the caller's token, protected-resource metadata, origin allow-list, per-person rate limit.
- Teams bot: Bot Connector token verification (issuer, audience, endorsement, serviceUrl, key refresh), personal chats from one tenant, Teams accounts mapped through audited admin-created identity bindings, answers as Adaptive Cards from a new worker stage that re-checks access when sending, feedback and consented expert escalation from the card, Teams app package declaring the bot and the `ruleChanged` notification type (ADR-077).
- Answer feedback (`answer_feedback`) in the API, the web app and Teams; Ask opens an answer from `/?job=…`.
- Fixed during the work: a legacy `MCP-Protocol-Version` header with modern `_meta` was served instead of rejected; Bot Framework retries would have conflicted because the question time came from the server clock (now the activity timestamp); a reply leased five times could break the attempts check; card citation text and the web feedback route's empty response.
- Verified: all CI configurations (offline 353 with skips, database suites as CI runs them, API contract 49, full 353), restricted-role staging check for the answer and worker roles (identity fence, no status writes), 44 Playwright tests, build, type, lint, token and API-type checks.
- Open: run against a real tenant (M7 gate); Teams/notification wiring in the AWS runtime; `typ: JWT` tokens from Entra (M8).

## 2026-12-03 — M8a Entra sign-in, SCIM provisioning, roles from groups (branch `m8/identity`, on top of `m7/teams`)

- API accepts Entra v2.0 user tokens for one tenant with the configured scope; people are identified by their object ID across web, Teams and agents. SCIM 2.0 Users/Groups for Entra provisioning with soft deletion, automatic bindings and contacts, group-to-role mappings set by an administrator, identity audit, and a least-privilege SCIM database role. Web: sign-out and re-sign-in when the session expires (ADR-078, IDENTITY_SETUP.md).
- Fixed during the work: unmapping a group did not remove the role (the recompute skipped workspaces whose only mapping was inactive); the SCIM role check refused `workspaces`, which has no row security and which the role does not need.
- Verified: Entra token tests (tenant, version, audience, scope, app-only, keys), SCIM flow against PostgreSQL in Entra's request order, restricted-role staging check (cannot delete people, read rules, map roles or erase audit; other organization sees nothing), 46 Playwright tests.
- Next: M8b permission regression suite; M8c audit export and DPDP retention/deletion; M8d security pack.

## 2026-12-03 — M8b permission regression suite (branch `m8/access-matrix`, on top of `m8/identity`)

- Access matrix: 9 personas × 21 paths checked against PostgreSQL, plus five ways access ends across ten content paths, reviewer revocation and Entra deprovisioning; `docs/security/ACCESS_MATRIX.md` generated from the suite and kept in sync by a test (ADR-079).
- Finding fixed: notifications were still sent to a person whose identity links were all turned off; delivery now requires an active identity link.
- Verified: matrix under the superuser and the CI test role, full backend suite, offline configuration, restricted-role staging check (worker delivery still works).

## 2026-12-03 — M8c erasure, retention and audit export (branch `m8/retention`, on top of main after #102)

- Source erasure and person erasure as a governed exception to retire-never-delete: content removed everywhere it flows, structure and a tombstone with file digests kept, rule versions redacted and retracted, two different owners required; object-store versions deleted by a separate re-runnable step. Retention windows for answers, notifications and rejected uploads. Hash-chained audit export with verification. Admin CLI commands, migration 0056, DATA_RETENTION.md, DPA template for counsel (ADR-080).
- Gate test: a unique phrase planted in a source and all derived locations, and a person's name and e-mail, are absent from every text/JSON/array/binary column of every table after erasure.
- Found during the work: the purge read the wrong revision column (caught by the test); the access-matrix fixture now skips answering from a rule that no longer exists.
- Open: principal ids derived from user names survive erasure (opaque ids planned); vacuum/backup horizon is documented, not enforced; the purge role and scheduled `apply-retention` are not wired in AWS.

## 2026-12-03 — M8d security pack and security checks (branch `m8/security`, on top of `m8/retention`)

- Security checks workflow (dependency audit for Python and web, Bandit, secret scan, CycloneDX SBOMs; every change and weekly) with two gates that pin reviewed findings to exact lines and audited secrets by hash; Dependabot. Threat model, questionnaire answers, penetration test scope and pack index; SECURITY.md updated (ADR-081).
- Found by the scan: Next.js 14.2.35 had a critical and several high advisories with no fix on the 14 line. Web app upgraded to Next.js 16.5.0 and React 19 (async route params, proxy instead of middleware, ESLint 9 flat config, effect fixes). Also found: an effect returning the Promise from `scrollIntoView`, end-to-end helpers that could read a list refresh instead of the write, and Bandit's baseline letting a new SQL injection through in an already-baselined file.
- Reviewed: 20 Bandit findings (all false positives, reasons recorded), 4 audited test secrets, full git history scanned clean, 0 Python and 0 web vulnerabilities.
- Open: independent penetration test; container image scan; actions and base images pinned by digest; WAF and monitoring with the AWS runtime; adversarial prompt-injection tests (M9).

## 2026-12-03 — M9a evaluation harness (branch `m9/evaluation`, on top of `m8/security`)

- Own synthetic suite (Halden Instruments: 8 rules, 36 cases across answer, temporal, known-at, abstain, access, injection) and a harness that publishes through governance and answers through the real path with scripted models; independent oracle from the suite file; per-kind gates; seven hostile-model scenarios; CLI with JSON/Markdown reports; CI job *evaluation* with the report as an artifact (ADR-082).
- PS-07 stays outside the repository as a local benchmark with file fingerprints (product owner's decision); not yet run, it needs live extraction.
- Found: an overall accuracy floor hid a total time-travel regression (85% overall), so floors are per kind; my first runner fixed "now" before building the corpus; the Orion override is client-specific and must use applicability, not be a general rule.
- Deliberate regressions (date ignored, access removed, number guard off) each fail the gates. Known gap, reported every run: generator and verifier both compromised and adding unsourced text without numbers.
- Open: live-model runs (need the deployed worker); suite breadth; PS-07 run.

## 2026-12-03 — M9b drills, automatic embedding indexing, shorter answer leases (branch `m9/drills`, on top of `m9/evaluation`)

- Drills (`ops/drills`) against a real local stack with least-privilege roles: load with concurrent ingestion, worker crash (graceful and hard kill), backup/restore and serve from the restore. Weekly CI workflow *Drills*; results and capacity guidance in docs/operations/DRILLS.md (ADR-083).
- Found by building the drills: nothing in the application created embeddings, so vector search and the knowledge scan's disagreement check were inert in any deployment (pending since ADR-011/022; the M9a harness hid it). Added a governed, metered `index` worker stage; the evaluation now uses it. Its first version used a row lock the worker role may not take; replaced with an advisory lock shared with source purges so erased text is never embedded after a purge.
- Answer leases: 90 s, renewed before each model call; hard-kill recovery 304 s → 94 s.
- Measured (2-vCPU container, simulated 0.2 s model calls): throughput scales almost linearly with answer workers (48 → 288 answers/min for 1 → 8 workers); all answers correct under load; backup restored with policies, grants, answers and audit chain intact.
- Open: live-model latency and production sizing; RDS restore drill; connection pooling for several API tasks.

## 2026-12-04 — M9c observability and runbooks (branch `m9/observability`, on top of `m9/drills`)

- Content-free JSON logs (allow-listed fields only; error class, never message), an access event per API request with route template and request id, `/health/ready` checking the read role and row security, worker metrics in CloudWatch Embedded Metric Format (stage counters and an organization snapshot of queues, retries, failures, embedding backlog, notifications, Teams, model calls and budget), and `admin ops-status` (ADR-084).
- MONITORING.md (signals, alarm set with thresholds) and RUNBOOKS.md (R1–R11). Writing the runbooks against the code found a missing capability: no command disables one person immediately; recorded as a gap.
- The load drill now checks the real processes' logs: a snapshot under the worker role, no stage failures, JSON only, and no question or rule text anywhere.
- Dependabot: majors that cannot work yet are held back; Actions grouped.
- Open: deploying alarms (AWS runtime), tracing, screening metrics, an immediate disable command.

## 2026-12-04 — M9d immediate suspension (branch `m9/suspend`, on top of `m9/observability`)

- `admin suspend-person` / `lift-suspension` (migration 0057, ADR-085): one step turns off the person, every identity link and every membership; SCIM cannot re-enable a suspended person; lifting restores exactly what was active unless Entra deactivated them meanwhile. Added to the access matrix's "when access ends" table (all ten paths). Closes the gap found in M9c's runbooks.
- The SCIM role check now also refuses a role missing a required read grant. **Upgrade note:** existing deployments run `GRANT SELECT ON principal_suspensions TO <scim role>;`.

## 2026-12-05 — M10a effective dates and two bug fixes (branch `m10/core-loop`, on top of `m9/suspend`)

- Bugs: entity creation returned the persistence tuple inside `entity_id` (now `entity_id` plus `similar`); the AWS runtime left a new CA file on disk per database role (now one 0600 file per process, removed at exit).
- Effective dates (ADR-086, migration 0058): the model copies the words that say when; code resolves them against the message's sent time in the workspace's time zone, with a basis (stated, resolved, ambiguous, unresolved). Reviewers see the words and the basis; an unresolved date is no longer silently set to today, and an ambiguous one must be checked. The API takes a calendar date read as midnight in the workspace's zone (previously UTC midnight, 5:30 am in India).
- Tests: 417 backend (date resolver with Indian and Hinglish forms, day boundaries across zones, chat and email sent times, phrase verification, database round trip); 14 review end-to-end cases on desktop and mobile.
- Next: change cases (one change across channels), configurable approval chains with a client approver, Teams bot in team scope.

## 2026-12-05 — M10b change cases (branch `m10/core-loop`)

- One change, many mentions (ADR-087, migration 0059): proposals naming the same setting for the same client (aliases resolved), with the same kind of value, within 30 days, join one case as supports, restates or contradicts. The owner sees one entry per change with the other mentions and contradictions listed first; staging it brings the readable supporting mentions in as evidence and closes the case.
- Found while testing: the triage fixture gave every rule the same parameter, which would have merged unrelated changes; fixture fixed. A pure-word rule missed "PO price tolerance" vs "price tolerance - percent of line value"; matching now requires two shared words covering half the shorter subject plus the same kind of value.
- Tests: 424 backend (matching rules, database round trip across chat and email with an alias and a contradiction, access-revoked mention neither shown nor used as evidence); review end-to-end on desktop and mobile.
- Next: configurable approval chains with a client approver and deadlines; Teams bot in team scope.

## 2026-12-05 — M10c approval chains (branch `m10/core-loop`)

- Configurable approval chains (ADR-088, migration 0060): owners define a versioned chain per risk level with ordered and parallel steps, k-of-n approvals, working-day deadlines, escalation and a client step. Votes are bound to the reviewed digest; the submitter never votes; one rejection rejects; delegation is recorded. The final reviewer cannot approve until the chain has approved. The worker records reminders and escalations; it never approves.
- Web: an Approvals tab (evidence, chain progress, approve/reject with a reason, hand on to someone else), chain progress and a blocking note on the final review, and an Approval chains editor in Setup.
- Found while testing: `workspaces` had no row-level security, which the governance role check requires now that it reads the time zone; added. The expired-session e2e test aborted on the sign-in redirect on mobile (also on the previous commit); it now tolerates the aborted first load.
- Not done yet: delivering reminders by Teams or email; client approvers who are not workspace members.
- Next: M10d client approver (signed link, email-reply approval), reminder delivery, Teams bot in team scope.

## 2026-12-05 — M10d client approvers and sent approval alerts (branch `m10d/client-approver`)

- Client approvers without accounts (ADR-089, migration 0061): owners register people at a client; client steps can include them and can choose to share the source passages. When their step opens, they receive an e-mail with a link for that one change; the page shows the change and records approve or reject with a reason. Links are hashed, single use, expiring, revoked on reissue or removal, and never in a URL path. An owner can get a link to pass on when e-mail is not configured; that vote is marked as such.
- Approval alerts are now sent: step opened, reminder at half time, escalation at the deadline, on each person's chosen channel, never with rule text, each once.
- Web: public `/approve` page (no sign-in, token read from the fragment and removed from the address bar), Client approvers in Setup, client people and share-evidence in the chain editor, "Get a link" for owners on the chain, reminders open the Approvals tab. Conflict messages from the API (an edited change, a closed step) are now shown as written.
- Found while testing: only SCIM may create principals; a client approver principal now has a reserved prefix that the database refuses for sign-ins and memberships, with one narrow insert policy for it. A development double-run of the page's effect lost the link token; the token is now read once.
- Not done: approval by e-mail reply (forgeable sender; needs DKIM and a per-change code), Teams approval cards.

## 2026-12-05 — M10e Teams in team scope (branch `m10e/teams-team-scope`)

- Channels picked up promptly (ADR-090, migration 0062): the bot can be added to a team with resource-specific consent to read channel messages. A message in a connected channel makes the connector fetch that thread now through Graph with its usual access check; the bot keeps no message content and never answers in a channel.
- Approval cards: approvers on Teams get requests, reminders and escalations as a card in their bot chat, with Approve / Reject and a required reason when the deployment shows rule text in Teams; a vote is refused if the change was edited after the card was sent.
- Manifest: team scope, `ChannelMessage.Read.Group`, and the description of what the bot does with channel messages (required for consent). README updated (sections 5 and 6).
- Not done: real-tenant run (still the main open gate for all Teams work), private/shared channels, group chats, Slack.

## 2026-12-05 — M11 capture accuracy suite and instruction warnings (branch `m11/accuracy`)

- Capture suite (ADR-091): 302 hand-labelled messages, fictional AP shared-services team, English and Hinglish, four clients; `python -m ruleledger_eval capture`, gated in CI. Labelling rules in the suite.
- First-run results, recorded before any fix (batch 1 was written alongside the fixes and is not a fair test):
  - Batch 1 (130): dates 3 misses ("ab se", "parso se", "new FY"); grouping precision 0.75 (price/quantity tolerance and two different thresholds merged).
  - Batch 2 (68, held out): dates 100%; grouping precision 0.83, recall 0.96; relations 0.91; injection recall 0.89, false alarms 1.1%. Some errors were inconsistent labels.
  - Batch 3 (53, held out): dates 100%; grouping precision 0.92, recall 0.96; relations 0.93; injection 100% / 0%. Two of the three merges were labelling inconsistencies.
  - Batch 4 (51, hard negatives and a few mentions, held out): one merge, which was a label inconsistency.
- After general fixes and consistent labels (302): dates 100%, no confident wrong date; grouping precision 1.00, recall 0.985; relations 0.978; injection warnings 100% of attacks, 0 false alarms. These final numbers are on data we tuned against; quote the first-run ones.
- Instruction warnings on proposals (migration 0063): the owner sees why a source looks like instructions to an AI; nothing is dropped.
- Known gaps: 30-day case window (one pair split); extraction accuracy unmeasured until a live model run (`--bedrock-model`); the suite is ours, a real team's held-out set is needed.

## 2026-12-05 — M12 lead time (branch `m12/lead-time`)

- Lead time per rule change (ADR-092): said → proposed → each approval step → final review → published, and adoption (80% acknowledged) separately. Owner report in the API and a "Lead time" page: median, 90th percentile, share within a day, where each change waited longest, what is still waiting and on whom.
- No new tables: everything comes from timestamps already recorded (change cases, candidates, votes, publications, notifications, acknowledgements).
- Open: a "before" baseline must be measured at the client to show improvement, not just where time goes; hand-typed changes start at submission.

## 2026-12-05 — M13 Slack channels (branch `m13/slack`)

- Slack connector (ADR-093, migration 0064): threads as chat transcripts, channel members (mapped to people) as access, read-only bot token, Events API endpoint with signature checks as a fetch signal. Owner request, separate-administrator approval, `activate-slack` admin command; `link-slack` / `unlink-slack`. Setup in `integrations/slack/README.md` with an app manifest.
- Found while testing: grants for any activated connection required a Microsoft consent record, which would have given Slack members no access; now only activations with a consent broker require it (every Microsoft one must).
- Not done: Slack files, a web screen for requesting connections (API only, as for Microsoft), a run against a real Slack workspace.

## 2026-12-05 — M14 Connections screen (branch `m14/connections`)

- Sources → Connections (ADR-094): request a Teams or Slack channel by pasting its link, name it, and see every connection's status, size, freshness and failures; administrators approve in the same place after three explicit checks. `GET/POST /governance/connections`; requests carry a label (migration 0065).
- Not done: switching a connection off from the app; mailbox/library pickers (identifiers still come from an administrator).

## 2026-12-05 — M15 scanned PDFs and page photos (branch `m15/ocr`)

- OCR (ADR-095, migration 0066): scanned PDF pages and PNG/JPEG/TIFF page images are read on the worker with local Tesseract (English + Hindi) and go through the same layout rules as text PDFs (headings, lists, tables, sections, citations). Text pages of mixed PDFs are not re-read.
- Every OCR'd block keeps its weakest word's confidence; owners, reviewers and client approvers see "Read from a scan", with an alert below 80% to check numbers against the original. Unreadable pages are refused to review.
- Uploads up to 16 MiB (was 1 MiB) for binary documents; images admitted through the reviewed quarantine.
- Found while testing: Tesseract's size estimate overshoots by up to 40% on one line in a dozen, which made the second "2." heading a top-level title; capped by the ink box and same-level sizes clustered. On a blurred scan a lakh figure was misread with a 76% page average; this is why confidence is per word, not per page.
- Not done: real scans from a pilot team (accuracy so far is on synthetic pages only), orientation detection, handwriting, Hindi accuracy, streaming upload as the web default.

## 2026-12-06 — M16 pausing and disconnecting connections (branch `m16/connection-controls`)

- Owners pause, resume and disconnect connections from Sources → Connections (ADR-096, migration 0067). Pause stops reading and ignores provider signals; what was read stays citable. Disconnect shows which current rules quote the connection and would stop being answered, needs a reason and that count confirmed, and is refused if the count changed; it is permanent (database trigger). All three are audited.
- Found while building: the existing disconnect silently takes every rule quoting the connection out of answers; and the governance role could not withdraw grants (rows were lock-only), so the first version failed under the real role. Added one revoke-only policy rather than general UPDATE on grants. A "revoked grants are final" trigger was tried and dropped: the connector's ACL refresh legitimately re-grants on the same rows.
- Not done: keeping a rule while dropping its source (republish from another source first), erasure from this screen.

## 2026-12-06 — M17 Teams channels by membership (branch `m17/teams-membership`)

- Found in the full review: every Microsoft source used the delegated pilot model (at most five consenting people could ever see it), the employee consent screen existed only in the old prototype, and the consent API was not mounted by any runtime. A 20-person team could not have used rules from its own Teams channel.
- Teams channels can now be activated by membership (ADR-097, migration 0068): the Teams app reads messages and members with its own resource-specific consent; every member in the tenant who is a Ruleledger person can see the channel's threads; leaving the channel removes access at the next refresh; guests from other tenants and shared channels are excluded. Admin command `activate-teams-channel`; manifest adds `ChannelMember.Read.Group`.
- Not done: mailboxes/SharePoint still capped at five people; no runtime wires any connector factory yet (Microsoft or Slack); not run against a real tenant.

## 2026-12-06 — M18 rule health and retiring rules (branch `m18/knowledge-health`)

- Found in the full review: the scan for outdated and disagreeing rules ran but nobody could see its findings; and a published rule could not be ended at all, only overwritten (a replacement for a period kept the old statement alive after it).
- Retirement candidates (ADR-098, migration 0069): end one current rule from a date, through the usual review and approvals; the rule is re-recorded ending on that date, still answers for earlier dates, and appears in Changes as "Retired". Nothing is deleted.
- Review → Rule health for owners: each finding with its rule(s); retire one (date, reviewer, reason) or mark it fine with a reason; audited; the scan stops re-flagging a rule whose ending is published.
- Not done: retiring a rule without a finding from the screen; the separate saved-conflicts queue.

## 2026-12-06 — M19 tenant fence and README (branch `m19/hardening-readme`)

- `extraction_runs` gets row-level security with the organization fence (migration 0070); it was the only tenant table without one. A new test fails if any future tenant table lacks RLS with an organization-fenced policy.
- README rewritten to describe what exists, what is not yet proven (no customer, real tenant or live model run) and how to run it; the deployment note no longer says CI runs bootstrap checks only. One unused import removed.

## 2026-12-06 — M20 screens for features that had none (branch `m20/missing-screens`)

- Insights (was "Lead time") gains "Questions people asked": questions found in connected channels and mailboxes, with their source and a filter; repeated questions point at missing or unclear rules.
- Changes gains "Sent to you": each person's own notifications, including recalls ("an answer you got relied on the earlier rule") and whether it was delivered.
- Setup gains "Audit log": every governance action, review event and publication in a period, viewable and downloadable as CSV (cells that a spreadsheet would run as formulas are defused; viewing is itself audited).
- Review → Deadlines shows the approval requests, reminders and escalations sent, and to whom.
- Not done: large uploads still go as base64 JSON (works up to 16 MiB); administrator tasks (suspend, link accounts, erasure, retention, activation) are still command-line only.

## 2026-12-06 — M21 who may read an uploaded document (branch `m21/source-audience`)

- Found while starting the email connector: a released upload was readable by its owner (and optionally one reviewer) for 24 hours and by nobody else, ever, so rules published from uploaded SOPs were never answered for processors, and after a day not for the owner.
- Owners now choose who may read each uploaded document (everyone in the workspace, reviewers and owners, owners only) with a reason, on Sources; the worker keeps per-person grants in step with membership every five minutes (ADR-099, migration 0071). Undecided uploads stay with the owners, renewed. The governance role still cannot create grants.

## 2026-12-06 — M22 forwarding addresses (branch `m22/email-in`)

- Owners create forwarding addresses (Sources → Connections) with allowed sender domains and who may read what arrives; clients CC or forward rule changes there (ADR-100, migration 0072, setup in integrations/email).
- The mail service posts signed raw MIME to `/inbound-email`. Mail is kept only from allowed domains with `dmarc=pass` in the receiving service's own Authentication-Results (forged headers ignored, tested), deduplicated by Message-ID, stored inside the existing manual-source boundary, and read like any email. Refusals log only outcome, sender domain and a hash. Own least-privilege role with a startup check.
- Not done: attachments are not captured (upload them); no runtime wires a mail service yet.

## 2026-12-06 — M23 administration in the app (branch `m23/admin-screens`)

- Organization administrators, granted only from the command line (`grant-admin`), get an Administration page: people with status, roles and linked chat accounts; suspend (reason, reference) and lift; link, move and unlink Teams and Slack accounts; Entra group to role mappings; retention periods; service health counts (ADR-101, migration 0073).
- Every action reuses the command line's audited function; the actor comes from the sign-in. Administrators cannot suspend themselves or each other in the app. Own database role with exact columns, column-level reads for health counts, provisioning-group membership and a startup check (tested by running every action under that role).
- Not done: purge and erasure stay on the command line by design; retention is applied by the operator's scheduled job; no runtime creates the administration role yet.

## 2026-12-06 — M24 shared mailboxes and SharePoint libraries for whole teams (branch `m24/group-access`)

- An organization administrator activates an approved mailbox or library request with a readers group (an Entra group) and a recorded statement (`activate-group-connection`); the group's current members are the audience, read with the app's own token, instead of up to five consenting people (ADR-102, migration 0074, setup in integrations/microsoft).
- Libraries must be owned by that group and each file must inherit its permissions; files with unique permissions are withheld. Membership changes re-grant or revoke at the next access refresh. Owners see "Readable by" on each connection.
- Not done: not verified against a real tenant (fails closed); mailbox Full Access and library-level permissions rest on the administrator's statement; no runtime wires the group factory yet.

## 2026-12-06 — M25 Google Workspace (branch `m25/google-workspace`)

- Google shared drives and Gmail labels as connectors, read with a service account (one scope per token, delegation only for Gmail and group membership). The audience is a Google group named by an organization administrator; members map to people through linked Google account IDs (ADR-103, migration 0075, setup in integrations/google).
- Drive files are granted only when their own permissions include the group; Docs, Sheets and Slides are exported to Office formats. Gmail follows the label's history. Administrators link Google accounts in the app.
- Not done: not verified against a real Workspace domain (fails closed); Gmail delegation rests on the administrator's statement; no runtime wires the Google factory yet.

## 2026-12-07 — M26 finishing items (branch `m26/finishing`)

- Owners retire a rule directly from an answer's sources (same retirement candidate and review as from a finding; one pending retirement per rule).
- Files shared in a connected Slack channel (PDF, Office, CSV, images) are sources of their own while they stay shared there; channel members read them. Needs the `files:read` scope.
- Attachments of accepted forwarded email (PDF, Office, CSV, images; content checked against format, at most ten) become sources with the address's readers.
- The web app uploads documents as raw bytes with size and SHA-256 (the API's existing stream route) instead of base64 JSON; the proxy bounds and forwards them.
- Not done: files added to an older Slack thread later are not picked up; attachments from mailbox and Gmail connectors are still recorded by name only.

## 2026-12-07 — M27 the Ledger identity (branch `m27/ledger-identity`)

- New visual identity across the web app: light and dark themes (chosen before first paint), Source Serif 4 for titles and rule text, Public Sans for the interface, a green accent for current rules, red for corrections, amber for anything waiting. Colour values live only in `web/tailwind.config.ts` (`npm run check:tokens`). The answer sits on ruled lines like a ledger entry. Design notes in `web/DESIGN.md`.
- Not done: no user research behind the choices; the Teams and Slack apps were restyled in M28.

## 2026-12-07 — M28 visual pass (branch `m28/visual-pass`)

- Every page and tab screenshotted in both themes at desktop and phone width with an axe check (WCAG 2.1 AA): 0 findings, 0 console errors (`SWEEP=1 npx playwright test e2e/sweep.spec.ts`; `LIVE_URL=…` runs the same against a real API).
- Fixed what the sweep and a run against synthetic staging found: warning colours, raw status and role codes on screen, sources shown by id (now by upload title, connection name or "Email sent to …", also in Review and Documents to update), passage locators in words ("page 3, line 12"), a rule sentence taken as a document's title, no branded sign-in page (expired sessions landed on next-auth's default page, whose logo the CSP blocked), keyboard gaps in the account panel, dates in cards and e-mails ("1 May 2026"), an HTML body for change e-mails, Teams and Slack app colours.
- Not done: an answer citing a heading-less upload says "Source 1"; showing the uploader's title there needs the worker role to read upload titles, which was left for a deliberate decision.

## 2026-12-07 — M29 parse leases renew (branch `m29/lease-and-drops`)

- A parse renews its 60 s lease every 20 s while it works, only while it still owns the job, up to 2 min + 1 min per MiB (at most 15 min); a hung parse still lapses and is retried (ADR-104).
- Evidence: a 15.7 MiB, 32-page scanned PDF (the largest tested, just under the 16 MiB cap) parsed in 76 s on attempt 1 with a rival worker polling every 5 s; on the previous code the rival took the job at about 60 s and the first attempt's work was refused (DRILLS.md). Six database tests with a 3 s lease cover renewal, crash recovery, lost leases, the ceiling and unchanged failure outcomes.
- Hygiene, checked against the code rather than taken on trust: the "dead" verifier clause in `verified_answers.py` is not dead (`1 == True` in Python, so `{"complete": 1}` passes the dict comparison; the `is not True` check rejects it, and a test already covers it), so it stays with a comment. RLS reviewed on a migrated database: all 99 tenant tables have row security and an organization-fenced policy; the four identity-scope policies are RESTRICTIVE; no table forces RLS, so a table-owning role skips it — six of seven startup role checks already refuse that through `row_security_active`, and the worker's check now does too (tested with a real unprivileged owner role). CI never ran the M23, M24 and M25 database tests (`test_administration`, `test_group_access`, `test_google_workspace` silently skipped); the database job now runs them. `frontend/README.md` says it is superseded by `web/`.
- Not done: base images are still unpinned (Docker Hub was not reachable from the build environment); upload screening still has a flat 60 s lease (not drilled; the scanner has its own timeout); renewal is time-based, not per page, so a parser stuck before the ceiling holds its job until the ceiling.

## 2026-12-07 — M29 unchecked extraction items reach the owner (branch `m29/lease-and-drops`)

- Items the model proposes but that fail validation (most often a paraphrased quote) are kept with their reason, the passage if the model named a real one, and the model's reading, instead of being dropped as a count; a run whose items all fail is recorded instead of failing (ADR-105, migration 0076).
- Owners see them under Review → Found in sources and decide in one step: not a change, or a real change, which becomes an ordinary proposal with the passage as its quote and then follows the usual staging and review. Audited; only owners who can read the document see them; another organization never does (tested, including under the least-privilege governance role).
- Measured per workspace over 90 days: items proposed, dropped, surfaced, judged real, judged not a change; shown under the list.
- Not done: no live-model numbers yet (scripted models only), so the real drop rate is unknown; owner decisions are not yet turned into evaluation cases automatically; no confidence-based routing.

## 2026-12-08 — M30 corrections into evaluation, sealed held-out sets (branch `m30/corrections`)

- `export-corrections` (admin command) writes a workspace's owner corrections as a private capture-style set: staged proposals with the owner's value, client and date as truth and the fields the owner changed; unchecked items judged real or not a change. Identifiers redacted, company, authors and source ids withheld, owner-only, audited, refused inside the repository (ADR-106).
- The harness runs such a set extraction-only with a breakdown by origin; `seal` plus `--ledger` labels every run first (quotable) or repeat. Tested: export shape, redaction, owner-only, repository refusal, oracle run, sealing rules; dry-run of the CLI path.
- Not done: no live-model run yet (needs approved staging and model budget), so no real numbers exist; answer feedback is not exported; a person still has to label the pilot's held-out set with the team lead.

## 2026-12-08 — M31 answer trust (branch `m31/answer-trust`)

- Evaluation: wrong answers to answerable questions and answers to uncovered questions are each gated at zero; coverage (answerable questions answered) needs 80%; abstention precision reported. Previously a model wrong on up to a fifth of answerable questions passed, because a wrong answer and a refusal counted the same (ADR-107). Tests prove each gate fails on deliberately bad results.
- Insights → Answers for owners: answered, not covered, marked "not right" (and how many answers were rated), expert reply time and who is still waiting; week by week beside published changes, highlighting a rise while changes were published. Counts only.
- Not done: scripted models pass the new gates trivially; real numbers need the live-model run. The weekly rise is a prompt to look, not an alert.

## 2026-12-08 — M32 did the change land (branch `m32/landing`)

- "Who has seen this" on a change now also says how many people whose answer relied on the earlier rule have asked again since (and who has not), and how many questions were answered from the rule in the 14 days before versus since, flagging "may not be clear" when the daily rate more than half again exceeds the rate before (ADR-108). No new table, route or screen.
- Not done: only questions asked through Ruleledger count; no comprehension spot checks.

## 2026-12-08 — M33 deployable AWS staging (branch `m33/deploy-ready`)

- AWS API wires every role it is given (release, administration, SCIM optional; absent means off) and signs in with Entra; no longer serves the old `frontend/` prototype (ADR-109).
- `web/` deploys: standalone Next.js image, its own private ECS lane, the internal load balancer's default with the API's paths routed to the API; settings from its own secret.
- Upload screening on AWS: screening lane plus a ClamAV sidecar on loopback (the scanner refuses any non-loopback host), live signature updates through a NAT gateway only the screening task may use, HTTPS only; screening leases now renew (fails without renewal, tested). Answers cite uploads by their title.
- AWS_ACTIVATION.md lists all nine database roles, the web secret keys and the screening step. CI builds and probes all three images.
- Not done: Terraform not run here (files parse with an HCL parser; CI validates and runs the contract tests); images built only in CI; uploads stay in the database in staging; inbound email and newer connectors not wired on AWS; base images not digest-pinned.

## 2026-12-08 — M34 one role plan, provisioned and proved (branch `m34/role-provisioner`)

- `ruleledger.roles`: every restricted database role's grants built from the same contracts its start-up check enforces; create-or-reset (hand grants removed), worker roles fenced by their own policy. Synthetic staging now uses it (SMOKE OK) (ADR-110).
- Verification logs in as each role, refuses privileged flags, runs the role's start-up check and counts another organization's rows everywhere it can read. All six synthetic-staging roles pass; tests show it catches an unfenced table, a hand-added write grant and a BYPASSRLS role, and that a failure part way through provisioning leaves no role.
- AWS: the migration task provisions and verifies every role from `role_passwords` in its secret and logs the evidence; it refuses before connecting without valid passwords. `admin provision-roles` / `verify-roles` for reachable databases.
- Not done: not run against RDS (no AWS run yet); the cross-tenant count is meaningful only after data is loaded (activation re-runs the task); identity-scope denials inside an organization still verified by hand.

## 2026-12-08 — M35 staging test windows (branch `m35/aws-pipeline`)

- Two workflows open and close a time-limited staging window (ADR-111): open (your approval) builds this commit's images, turns the runtime on, migrates, sets up the first tenant, provisions and proves the database roles, starts services and smoke-tests them; close (manual and hourly past the window's time) turns everything billed by the hour off, stops the database and proves nothing is left. GitHub signs in by OIDC; no AWS keys stored. One-time bootstrap: state bucket, the two roles, a delegated DNS zone and a self-validating certificate. Runbook with a live-test checklist: `docs/engineering/AWS_PIPELINE.md`.
- Fixed before a first live run could hit them: the load balancer was unreachable (now internet-facing for listed /32s only, when asked); the web server's API calls would have had no route from a public load balancer (now direct inside the VPC, web task only); the migration task copied a password RDS rotates weekly (now injected from RDS's own secret); current Claude models need inference profiles and do not support `CountTokens` (in-geography profiles allowed, `global.` refused, IAM scoped through the profile, byte-bounded ceiling check); a fresh database had nobody who could sign in (first tenant from the migration secret, create-only).
- Tested: tenant setup, migration refusals, profile rules and byte bound, the secrets helper against the runtime's own parser, the smoke checks against healthy and broken deployments, IP allow-list, `window.sh` against stand-in `terraform`/`aws` (shellcheck clean); Terraform contract tests extended (public window locked to listed ranges, `0.0.0.0/0` and `global.` refused, profile IAM, DNS record).
- Not done: no Terraform binary here, so `terraform validate`/`test` and the bootstrap run only in CI; actionlint not run here (workflows parsed and checked for unsafe input use instead); nothing has run against AWS yet; Teams, Slack, inbound email and SCIM cannot reach an IP-locked window; admin commands have no path into the private database.

## 2026-12-08 — M36 live-model evaluation, test pack, cost and sign-in fixes (branch `m36/live-eval`)

- Live-model evaluation (ADR-112): `python -m ruleledger_eval run|capture --bedrock-policy <worker policy> --max-usd N` runs the Halden suite and the capture suite on the real Bedrock models from the administrator's machine, through production's governed path (`answer_models`, `GovernedModel`) with a capped in-memory ledger; the report records spend by stage. Tested end to end through the harness and database with a stand-in Bedrock client.
- Live-window test pack: `evaluation/live-pack/` — 10 Halden files (Word, PDF, Excel, email, transcript) whose rules and dates match the suite, plus traps (instruction inside a document, meeting remark, draft, lower-authority FAQ, sensitive numbers), and a 27-case answer key. Tested: every file passes the upload check and the product's parsers find every suite rule.
- Found while writing the deployment guide: web and API had no route to Microsoft for sign-in (now one NAT per running window, usable only by web, API and screening; workers stay sealed); foundation left the database running and AWS restarts stopped databases after 7 days (foundation, close and the hourly check now stop it); the model budget could not be changed after the first window (now follows the migration secret).
- Not done: answers marked "not right" are still not exported (labelled by hand); no live run yet; Terraform changes validated only in CI.

## 2026-12-15 — Switch identity (branch `design/switch-identity`)

- New look across the web app (web/DESIGN.md): navy app bar with an "Ask a question about your rules" box that asks from any page, Teams-style icon rail, Figtree (self-hosted), cards with soft shadows, rounded status tags, the switch logo, and the switch line for "How this rule changed" on Ask. The account menu shows the name Microsoft gave at sign-in.
- Tested: all Playwright tests on desktop and phone; axe finds nothing in light or dark; token check.

## 2026-12-15 — M37 people from Microsoft Entra (branch `m37/directory`)

- Directory sync (ADR-113): the API reads the tenant's people (department, job title, manager, enabled) and chosen groups with an application token and writes them as SCIM would, through the SCIM role; one transaction per sync, every run recorded, refusals carry the missing permission's name; stops instead of retiring most people at once; SCIM-managed people left alone; the first owner keeps their principal. Hourly in staging; "Sync now" for administrators.
- Administration → Directory: sync status, health (no department, manager or email), departments, paged people search with department filter, and groups brought in from Microsoft for roles. Erasure clears department, job title and manager.
- Staging: `features.directory` adds the SCIM role and asks for the directory app's secret; the SCIM endpoint stays off.
- Tested: Graph parsing and refusals offline; sync, roles from groups, leavers, re-joiners, the mass-removal stop and SCIM coexistence against PostgreSQL; the API routes; the secrets helper against the runtime's parser; Playwright for the Directory tab. Full Python suite passes (two date tests need a UTC database clock, as in CI).
- Not done: never run against a real tenant (needs the test users and the two permissions); pickers and lists elsewhere still show principal IDs (M38 brings names, departments and managers into them); no delta queries.

## 2026-12-15 — M38 approval chains that follow the organisation; people by name (branch `m38/structure`)

- Chain steps choose approvers from Entra (ADR-114): the proposer's manager, their manager's manager, or reviewers in the proposer's department, with named people as the fallback. Resolved once per change and kept; only active reviewers and owners; never the proposer; client steps stay named.
- Pickers search by name, email or job title, own department first, with a department filter, instead of listing IDs (asking an expert, choosing a reviewer, handing on an approval, chain steps, escalation). Chain summaries and progress show names and say when a fallback was used. A rename does not invalidate a decision already read.
- Tested: resolution, fallback, a directory change during an approval, names vs the decision digest, client steps, picker order (PostgreSQL); Playwright for every changed picker and an organisation-following chain. Full Python suite and all browser tests pass; OpenAPI and web types regenerated.
- Not done: Teams cards and emails still show IDs in places; pickers are single-choice (a step adds people one at a time).

## 2026-12-16 — M41 sender filters for mailbox connections (branch `m41/sender-filters`)

- Shared mailbox folders and Gmail labels can be limited to named sender domains (ADR-115), set when the connection is requested and changed later by owners. The connector reads only the sender before the message, so other mail is never downloaded; narrowing retires mail already read from removed domains (the screen warns first). Every change is audited.
- The connection request API now accepts Google shared drives and Gmail labels, which the screen offered but the API refused.
- Tested: domain rules; both adapters prove other senders' mail is never fetched; request, change, audit, the immediate recheck and the least-privilege governance role against PostgreSQL; the Google factory's query reads the filter; Playwright for asking with domains and narrowing a live mailbox. OpenAPI and web types regenerated.
- Not done: not run against a real tenant or Workspace domain; the administrator's approval screen does not yet show the filter.

## 2026-12-16 — M42 noise filter measurement (branch `m41/sender-filters`)

- `ruleledger_eval noise` puts the capture suite through triage as production runs it (thread context, fixed rules, batched model labelling with the same prompt and validation), then extraction on what passed. It reports the drop rate, real changes kept, every real change dropped (listed), precision of what passed, attacks passed, a label-by-label table, end-to-end recall over all real changes, and cost per 1,000 messages for triage and for triage plus extraction. Live with `--bedrock-policy` and a spending cap; `--oracle` checks the report and runs in CI.
- Found while building it: `capture` skipped triage entirely, so the filter's drop rate, the changes it loses and its cost had never been measured.
- Tested: the oracle keeps every change; a filter that drops everything is caught change by change; one that passes everything shows poor precision and lets the 14 attacks through; a broken reply leaves messages untriaged, never passed; thread context; cost per 1,000 messages through production's governed path and capped ledger.
- Not done: not run live (Bedrock access is blocked on the account); the suite is ours, so the real number needs a held-out set from a real team.

## 2026-12-16 — M43 everything in Mumbai, AI kept in India (branch `m41/sender-filters`)

- Bedrock's India profile (`in.`, Mumbai and Hyderabad) is now recognised by the worker's policy check, the gateway's token counting and Terraform's IAM statements; before, all three would have broken an `in.` model. A deployment in India accepts only `in.` profiles and in-region models: `apac.` and `global.` are refused there (ADR-116).
- The example worker policy is now `bedrock-policy.ap-south-1.example.json` (Titan Embeddings V2, Claude Sonnet 5 and Haiku 4.5 through `in.` profiles); staging examples and the setup guide use `ap-south-1`. `docs/operations/MOVE_TO_MUMBAI.md` is the step-by-step move, with a plan check before each irreversible step.
- Tested: profile rules by region (India profiles only in India; no `apac.` in India; `apac.` still fine elsewhere), the Mumbai example passes the worker's checks once filled in, the live evaluation and the secrets helper on the Mumbai example, gateway token counting.
- Not done: the move itself (founder runs the runbook); Terraform validated only in CI; Bedrock access is still blocked on the account.

## 2026-12-16 — M44 Send to Ruleledger from any Teams message (branch `m44/teams-capture`)

- Teams messages now have a **Send to Ruleledger** action (ADR-117). It works in one-to-one chats, group chats and channels, and takes an optional note on what the message changes. It arrives under Review as **From Teams** with the author, the time and the note; the process owner takes it in through quarantine or marks it not needed. Resending creates nothing new, and nothing is posted in the chat.
- The Teams app package now uses the Switch identity: navy accent, the switch mark as the colour and outline icons.
- Tested: submission from any chat type, refusal when empty, unknown, unlinked or too long, the package's message action matches the endpoint, the owner sees it with the note (PostgreSQL), Playwright for the Review card.
- Not done: attachments and images are not sent; not run against a real tenant.

## 2026-12-16 — M45 meeting transcripts with that meeting's consent (branch `m44/teams-capture`)

- Ruleledger can be added to a Teams meeting (ADR-118). It is granted consent for that meeting only (no tenant-wide transcript permission), posts one notice in the meeting chat, and only accepts an install by someone linked to a workspace member. After the meeting ends, the worker reads the newest transcript, retrying every 10 minutes for up to 6 hours. The transcript becomes a **Meeting transcript** submission for the process owner and is parsed as WebVTT once taken in. Removing the app stops it; it never answers in meetings.
- Found and fixed while testing: the worker's delivery step assigned a local variable named `teams`, which shadowed the `teams` module for the whole step function. The Teams stage raised `UnboundLocalError` every time, so the worker had never sent a Teams answer. No test exercised that stage; one does now.
- Found, not fixed: no deployment entry point builds the Teams bot. `create_app(teams_binding=...)` and `WorkerConfig(teams_client=..., meeting_reader=...)` are never set by the AWS factories, so the Teams app works only in tests until that wiring is added.
- Tested: the reader stays within that meeting's transcript paths and refuses bad organiser or meeting IDs; install, linked-only, end, ten-minute retry, six-hour stop, failure retry, removal, one submission per meeting, owner preview with speakers, acceptance as `text/vtt` (PostgreSQL); endpoint install, refusal, end without a person, removal, silence in meeting chat; the worker reads meetings at most once a minute; Playwright for the Review card.
- Not done: not run against a real tenant; recordings, meeting chat and files are not read.

## 2026-12-17 — M46 the Teams bot on the AWS deployment (branch `m46/teams-on-aws`)

- The AWS entry points now build the Teams bot when its runtime secret says so (ADR-119): the API gets the bot binding; the answer worker gets the bot client, answer detail, app URL and, with meetings on, the transcript reader. `ops/aws/staging_secrets.py` asks for the bot's client secret (not echoed), writes it only to those two lanes, and sets `enable_teams`.
- Terraform: with `enable_teams` in a public window, `POST /teams/messages` is reachable from anywhere, every other path stays limited to the listed ranges by listener rules, and anything else gets 403. The answer worker joins a new `teams_egress` group; the ingestion worker stays endpoint-only. Off by default; closing a window closes it.
- Tested: secrets per lane and the bot secret kept out of the Terraform variables, settings from the secret, the deployed API with and without Teams, the worker's Teams wiring, fail-closed on a partial secret; a Terraform test for the Teams window (rules, 403 default, egress only for the answer worker), run in CI.
- Not done: no real tenant; approval cards and change notifications need the governance lane, which AWS doesn't run; outbound HTTPS from the answer worker isn't narrowed to Microsoft hosts.

## 2026-12-17 — M47 Connections: what each source reads and whether it keeps up (branch `m47/connections-health`)

- Each connection now shows what it reads (in plain words, with the exact channel, folder, library or label), when it was last checked (normally every minute; "Behind schedule" after ten minutes without a check, unless the provider asked us to wait), when it last saw a new or changed item and how many this week, anything waiting to be processed, and how the noise filter sorted its messages over the last 30 days (possible rule changes sent to review, questions, discussion, set aside as noise).
- A line above the list counts live, paused and waiting connections, and how many need attention. The list now comes before the request form.
- The approving administrator sees what a request would read and, for a mailbox, its sender filter ("all senders in the folder" if none).
- Counts only, no content; no new grants (freshness comes from `connector_resources.observed_at`, the filter numbers from `message_triage`).
- Not measured: true end-to-end lag from a message being sent to it being read. Providers' own timestamps aren't stored, so the page shows the check interval, which bounds the delay before processing.
- Tested: the new fields and the 30-day window (PostgreSQL), the admin view of the filter, Playwright for the cards, the behind-schedule warning and the summary.

## 2026-12-17 — M48 approval by the size of a change (branch `m48/change-size-approvals`)

- Each change gets a size when assigned: new rule, change, retirement, or wording-only (an owner's declaration, refused if the kind, typed value or end date differs). Chains say which sizes they apply to (default: all); a change they don't apply to needs only the final review. The final reviewer sees the size, the effect on the chain and who declared a wording-only fix, and the routing is bound into the decision digest (ADR-120).
- Setup → Approval chains: "Which changes go through this chain"; the chain summary lists what it skips. Review: "Only the wording changes" when mapping a proposal onto an existing rule.
- Bug fixed: mapping a proposal onto a rule already in force never recorded which version it replaced, so publishing hit the "versions of a rule can't overlap" constraint and failed. Staging now records the version in force on the start date. Regression test added.
- Tested: chains applying to some sizes only, wording-only routing and the reviewer's view, refusals (new rule, value, kind) with nothing assigned, the staging fix end to end (PostgreSQL); Playwright for the chain editor, the stage form and the routing note.
- Not done: routing by who proposed the change (seniority); "My proposals" for the proposer is next (M49).

## 2026-12-17 — M48b a wording-only declaration is checked, not trusted (branch `m48b/wording-check`)

- Before, "only the wording changes" was refused only when the typed value, kind or end date changed, so "over ₹5 lakh" to "under ₹5 lakh" (same value) could skip a chain on the owner's word. Now `domain/wording.py` compares the meaning-bearing words of the current and new statements: numbers and number words, amounts and units, comparisons, negations and exceptions, obligations, "and"/"or", acronyms and names. Any difference refuses the declaration and names it (`"over" becomes "under"`). Spelling fixes, punctuation and word order pass.
- High-risk chains always cover wording-only fixes; the setting is locked in Setup and refused by the API.
- Tested: 17 meaning changes refused with the right reason and 10 wording fixes allowed (unit), "over" to "under" end to end and the high-risk lock (PostgreSQL), Playwright for the locked checkbox.
- Known limit: a meaning change in ordinary words ("goods" to "services") passes the check; the final reviewer, always a different person, is told to compare and reject.

## 2026-12-17 — M49 "What you sent": follow a proposal to the end (branch `m49/my-proposals`)

- Capture → **What you sent** (`GET /governance/my-proposals`, any member, own items only, last 90 days): every Teams message, meeting transcript, expert answer, know-how note or document the person sent in, with where it is (waiting for the process owner; not taken in, by whom and why; being checked; read), how many possible rules from it still wait for the owner, and each rule change made from it: not sent for review yet, in approval (step, who it's waiting on, due date), with the final reviewer (named), published (date), or not approved (date and reason, including a chain step's). A second list shows changes the person put forward themselves.
- Rule text appears only when the person can open the evidence behind the change; otherwise the item shows its stage and says why the wording is hidden.
- Tested: the full path from a forwarded message to published, final review, rejected-with-reason and not-yet-sent changes, a member without source access seeing stages but no text, other people's items never shown, strangers refused (PostgreSQL); Playwright for the tab on desktop and mobile.
- Not done: notifying the proposer when their item moves (they look it up here). Push notifications are task #63.

## 2026-12-17 — M50 the Value page with a pilot baseline (branch `m50/value-page`)

- Insights → **Value** (first tab, owner only): the funnel from messages read to approved and live rules (with noise set aside, not-approved changes, and conflicting and outdated rules flagged), what people got (answered from the rules, needed an expert, rated helpful, decision-to-live median), and **Before the pilot and now** for four measures with the owner's baseline, how and when it was measured, Ruleledger's own "now" where it can measure, the owner's labelled "now" for rework, and an estimate of lookup hours saved that states its formula (ADR-121).
- `GET /governance/value?days=` and `PUT /governance/value/baselines/{metric}`; new table `value_baselines` (migration 0083), audited.
- Tested: funnel and outcome counts, the comparison with Ruleledger's and the owner's numbers, the estimate, refusals (a "now" for a measure Ruleledger measures itself, a later measurement dated before the baseline, out-of-range values, unknown measures, non-owners) (PostgreSQL); Playwright for the funnel, the comparison and recording a baseline.
- Not measured: the time a person spends finding a rule with Ruleledger (answers don't record it); shown as such.

## 2026-12-18 — M51 honest states when AI is unavailable (branch `m51/honest-ai-states`)

- Answer attempts record why they failed (`ai_unavailable`, `ai_busy`, `ai_limit`, `ai_off`, `error`; migration 0084). Ask says what is happening while it retries and, when it gives up, what happened and what to do, and that an outage doesn't mean the rules don't cover the question. A provider failure never shows the "not covered: ask an expert" card. `GET /answer-service` warns people before they ask (unavailable, monthly limit, switched off, delayed). Admin → Service health now shows AI calls and failed AI calls in the last hour (ADR-122).
- Bugs fixed: the per-minute call limit raised the same error as the monthly limit, so a burst of questions failed for good (now waits a minute and retries); the same burst marked documents' rule finding as failed (now waits without using up an attempt).
- Tested: provider outage retried then failed with its reason and no not-covered card, per-minute limit waits 60 s, monthly limit and AI-off stop at once with their reasons, the service state and its reset by a later answer, a stalled queue reported as delayed, strangers refused (PostgreSQL); extraction waiting on the per-minute limit then completing; Playwright for the retry note, the failure message and the warning on Ask.

## 2026-12-18 — M52 names instead of internal IDs (branch `m52/names-and-ui`)

- People are shown by their directory name wherever the app named them by principal ID: who approved a change, who sent know-how or a transcript, who a question went to, who an overdue review is with, who asked for a connection (owner list and admin queue), topic owners, Setup → People, Admin → People and retention. One helper (`people.name_fields`) adds `<field>_name` next to the ID; the ID stays the identity and is shown when the directory doesn't know the person. A retired directory record still names the person in history.
- Teams: the expert picker offers name and department instead of `priya · reviewer`, and "Sent to …" uses the name (`escalate_question` now returns the expert's name).
- Overdue reviews say which rule (topic and rule name) as well as who has them; still never the rule text.
- Setup → People is a table (person, role, email on file, one action) with search above eight people and a count of people without an email; it stacks on phones. The email button now announces "Cancel email change for …" while open (it read "Add email" while showing Cancel).
- Not done here: email and Teams approval messages never named people, so nothing changed there. Workspace IDs are still shown in Admin → People (a workspace label is a separate fix).
- Tested: names on each list and their ID fallback, a retired directory record, the overdue queue naming the rule without its text (PostgreSQL); Teams expert choices and confirmation; Playwright for Setup → People on desktop and mobile; full suite 749, bare-Python foundation job, bandit gate.

## 2026-12-18 — M53 telling proposers what happened (branch `m53/proposer-updates`)

- When an owner takes in or turns down something someone sent, or a rule change from it is published or not approved (by the final reviewer or at any approval step), the people who proposed it get an update: e-mail, Teams, their daily digest or in-app only, as they chose for change notifications. The decider isn't told about their own decision. Messages say what happened, who decided and when, and name the rule (topic and rule name) only if the person can still open its evidence; never the rule text, the content they sent, or the reason. Those are in "What you sent", which the message links to (ADR-123, migration 0085).
- Capture shows a count of items with news (on the rail, in the phone menu and on the "What you sent" tab). Opening the list marks items "Updated" for that visit and clears the count.
- Bug found while testing: the web proxy refuses a POST without a JSON body, so "mark seen" sends `{}`.
- Not done: corroboration (evidence attached to an existing rule) sends no update; nobody hears when extraction finds no rule in what they sent.
- Tested: each event reaches the right people and not the decider; no rule text, content or reason in any message; the rule unnamed after access is revoked; people who left get nothing; in-app people get no e-mail; digest people get it in their digest; seen and unseen; idempotent recording (PostgreSQL). Playwright: the badge on desktop and phone, the e-mail link opening the list, marks and clearing. Full suite 756, bare-Python job, bandit, OpenAPI types.

## 2026-12-18 — M54 attachments from connected mailboxes (branch `m54/mailbox-attachments`)

- Email from a connected mailbox now brings its attachments in: each readable PDF, Word, Excel, PowerPoint, CSV or image (up to ten, signature-checked) becomes its own source with exactly the email's readers and lifetime. Access is renewed and revoked with the email's (sync, refresh, disconnect, consent withdrawal), and an attachment is marked deleted when the email is deleted, moved or edited to drop it. Named by its cleaned file name in the source list and, when the document has no title, in citations (ADR-124, migration 0086). Before this, only the email text was read and the attached SOP itself was dropped.
- The forwarding-address docs said attachments were "listed, not parsed"; they have been taken in since M22. The code was right; the docs were wrong.
- Not done: attachments in Teams messages (they are SharePoint/OneDrive links needing file access; a connected document library covers them), inline images, attached emails within emails.
- Tested: only readable, genuine files are taken in; readers follow the email's; an edit dropping an attachment, a deletion, lost access on refresh, and disconnecting each remove access; non-email items and email without attachments add nothing; names cleaned (PostgreSQL). Full suite 761, bare-Python job, bandit.

## 2026-12-18 — M55 retention per source (branch `m55/retention-per-source`)

- Administrators can set, per connection and forwarding address, how long content that never became part of a rule is kept (keep everything by default; 30 days to 2 years in the app). Anything a rule cites (current or past), a proposed change uses, or the owner hasn't looked at yet is always kept; attachments are judged on their own. Removal reuses purge-source's removal and leaves its tombstone (requested by the administrator who set the rule, approved by the rule). Shortening the period asks for confirmation. Applied by the daily `apply-retention` job, 500 revisions per run (ADR-125, migration 0087).
- Found while building it: a purged source's origin is renamed, so a connector seeing the same item again would fail on it. Retention keeps the origin, and a removed revision seen again is now a no-op instead of an identity conflict.
- Not done: retention still runs only when the operator schedules `apply-retention`; manual uploads have no per-source rule.
- Tested: removes only unused, old enough revisions; keeps cited attachments, proposed-change evidence and waiting proposals; tombstones; re-observation stays removed while edits come in; keep-everything default (PostgreSQL); admin listing, bounds, audit, owners refused, exact role contract. Playwright: the confirmation and saving on desktop and phone. Full suite 765, bare-Python job, bandit.

## 2026-12-18 — M56 public site, request access and onboarding console (branch `m56/public-site`)

- New `site/` app for nekora.app (Vercel + its own Neon Postgres): a homepage that only describes what is built (its centre is a live answer that changes with the date, drawn on the logo's switch), a request-access form with privacy notice, and an operator console to approve or decline requests and work through seven onboarding steps that end in the exact `tenant` block `tenant_setup.py` accepts (ADR-126).
- Security: operators are scrypt hashes in a setting (hashed from a hidden prompt); signed 12-hour cookie scoped to /console; same-origin checks; sign-in lockout; per-network and per-email limits and a honeypot on the form; the network address is stored only as a keyed hash. Declined requests are deleted after 180 days.
- Honest limits: one company per deployment stays; creating the deployment is still an operator task; the site sends no email; operators aren't notified of new requests; the privacy notice and agreements need an Indian lawyer's review and the Rule Ledger entity must exist before going live.
- Tested: unit tests for validation, tenant block, passwords and sessions; Playwright on desktop and phone with a real Postgres: the homepage interaction and accessibility (axe), form errors, saving, repeats, honeypot and cross-site refusal, operator sign-in and lockout counting, approval, tenant validation, the block, steps and audit. A production build. New CI job `site`.

## 2026-12-19 — M57 AI on Microsoft Foundry, US Data Zone (branch `m57/foundry-claude`)

- While Bedrock access waits on AWS support, the workers can run on Microsoft Foundry: Claude Sonnet 5.5 (generate, extract) and Claude Haiku 5.5 (rerank, verify) through the Anthropic Messages API, and text-embedding-3-large at 1024 dimensions for search, all on one Foundry resource. Only Data Zone Standard (US) deployments in a US region are accepted, checked against Azure (`ops/azure/foundry_check.py`) before any secret is written. One provider per deployment, chosen in Terraform (`model_provider`) and matched by the lane secret; Bedrock stays for the return (ADR-127).
- Removed from the local work: the Azure OpenAI chat adapter (regional GPT deployment) and the hashing "embedding". Kept: the extraction prompt v8 and the evaluation changes (context blocks, provider-failure retry of a triage batch, `--context`); `--azure-policy` became `--foundry-policy`.
- Compliance statements: homepage "Your data", DPA 3.6 and Schedule C (Microsoft and Anthropic as sub-processors, processing in the United States), security questionnaire, and an onboarding step "They accepted where AI runs". Cross-border transfer is flagged for counsel (DPDP section 16 / Rule 15, sectoral rules).
- Switching an existing deployment moves the extraction policy to the new model in the migration task; embeddings are rebuilt per model by the index job.
- Fixed on the way: Terraform's model-ID check refused the `in.` Bedrock profiles that ADR-116 relies on; a client-approver test failed on weekends (it assumed two calendar days were past the reminder point); the request form's focus on the first error could run before React drew the errors.
- Not done: no live Foundry call has been made; Foundry does not accept `temperature`, so answers are not bit-for-bit repeatable; the in-app admin pages don't show which provider is in use; prices in the example policy are placeholders.
- Tested: adapters with recorded replies (request shape, redaction, no temperature, refusals, no retries in production, key never in errors or repr), the policy's US-only rules, the Azure check, the worker's provider match, staging secrets for Foundry, the extraction-model move (PostgreSQL). Terraform test runs added for Foundry (run in CI; Terraform isn't available here). Full suite, bare-Python job, bandit, secrets scan; site unit, typecheck, lint and Playwright.

## 2026-12-22 — M58 small gaps (branch `m58/small-gaps`)

- Admin → Service health has "Where AI runs": each step's model, provider, where it was processed and call counts for the last 30 days, from metered calls, so it reflects what ran (ADR-128).
- Admin names workspaces instead of showing their IDs (people, groups, per-source retention).
- Proposers now hear two more outcomes: no rule was found in what they sent, and their material was added as evidence to a rule already in force. "What you sent" says whether finding rules is still going on and shows "Backs a rule" (migration 0088). Bug fixed on the way: a corroborated change stayed at "final review" in "What you sent" for ever.
- The site can ping a webhook (Slack, Google Chat, Teams Workflows) for each new access request, with the company only; the privacy notice says so.
- Found while checking the AWS deployment: the connector and governance workers are not started on AWS, so live connectors, change fan-out, approval reminders and all notifications don't run there yet. The code is tested; the wiring is the next big item.
- Not done: "nothing found" for documents uploaded directly; owners deciding an unchecked item "not a change" doesn't tell the sender.
- Tested: where-AI-runs from metered rows (Foundry, Bedrock India, single-region, unknown, older than 30 days excluded, administrators only, exact role contract); workspace names; nothing found end to end through extraction (and not when something was found), its message without the sent text; corroboration update, stage and message (PostgreSQL). Playwright: Service health table, names in Access and Groups, "Backs a rule" and "no rule found" in What you sent; the site's ping (one for a new request, none for a repeat, no personal details) and unit tests for its text and address rules.
