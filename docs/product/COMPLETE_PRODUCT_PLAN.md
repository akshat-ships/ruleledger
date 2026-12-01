# Ruleledger — complete product plan (AP first)

1 December 2026. Supersedes the "pause code" note in ENTERPRISE_REQUIREMENTS_V1 §8: discovery runs in parallel with the build. Scope is the complete product **except the live AWS production deployment**, which waits for startup credits. Everything else (code, tests, evaluation, staging-equivalent runs, security and operational evidence, buyer-facing material) is in scope and finished to release quality.

## 1. Problem and target

**Problem (discovery signal).** Operational rules in finance live across SOPs, policy PDFs, spreadsheets, client memos, meetings, Teams/Slack threads and email. Nobody knows which version is current, exceptions per client are tribal, and changes reach processors late. An EY senior manager on an applied-challenge discovery call described this as a large, multi-company problem and asked for one automated system that keeps all of it in one place and answers from it. One consultant's view is a signal, not demand proof; buyer interviews (OUTREACH_WAVE1) run alongside the build.

**Target market, fixed:** finance / accounts payable (AP) processing first, in two buyer types:

1. Finance and accounting outsourcers and BPOs serving many clients (each client has its own rule exceptions), e.g. the OUTREACH_WAVE1 list.
2. Shared-services AP teams in India GCCs and mid-market companies.

Other departments (HR, admissions, procurement) stay possible through the generic core but are not sold or built for until AP has a paying design partner.

**Product promise.** For any AP question (*"What is the price tolerance for Northwind's cement invoices as of 15 March?"*) give the rule that applies to that client on that date, the exact source passage, what it replaced, and the calculation where one applies. Flag outdated or conflicting content to the owner. Tell people when a rule they relied on changes. Capture new rules from meetings and chat, but only after the owner approves them.

## 2. Personas and core journeys

| Persona | Needs | Journey that must work end to end |
|---|---|---|
| AP processor | Fast, correct, cited answer; calculation on a real invoice | Ask in Teams or web → cited answer card with "as of", client scope, older versions labelled, calculation if numeric → feedback / "wrong answer" |
| AP lead / process owner | One place to approve rule changes, resolve conflicts, see what's outdated | Review queue → candidate with recommendation and conflicts → approve or reject → change goes live and is announced |
| Client delivery manager (BPO) | Client-specific exceptions kept separate and current | Upload client memo → scoped rule proposal → owner approves → only that client's answers change |
| Subject expert | Answer escalated questions without writing documentation | Gets escalation → replies in Teams/email → reply enters as a candidate → owner approves → asker notified |
| Controller / auditor | What was the rule on a past date, who approved it, from which source | "As of" and "as known at" query → version history with approver, digest and evidence |
| Tenant admin / IT security | SSO, permissions, data residency, audit, revocation | Connect Entra ID and SharePoint/Teams with least privilege → assign workspaces and roles → export audit → revoke |

## 3. What exists today

**Ruleledger (`main`, 82f147f, plus open branches):** organisation/workspace tenancy; a dual-clock claim store with publication and replacement; source revisions and access grants enforced on every read; durable ingestion and parse jobs; canonical blocks; extraction proposals that must quote their source exactly; owner catalog and source authority ranks; independent human review with a decision digest; hybrid retrieval; durable answer jobs with grounded composition and an independent verifier; inference budgets and usage; the connector framework and scheduler; Microsoft Drive (consent, OAuth vault, renewal, admin review, onboarding); a quarantine pipeline (ClamAV, review, release); resumable multipart upload; Bedrock and AWS runtime adapters; Terraform staging; a plain-JS UI. 190 tests pass against PostgreSQL 16 (branch `migrate/authority-resolution`).

**College MVP (parent repo):** about 19,000 lines of backend, 6,800 lines of Next.js UI and 8,500 lines of tests. Evaluated on the PS-07 AP corpus (160-question set; 98.8% recorded on the prototype benchmark, prototype evidence only).

## 4. Migration map: every MVP module and where it lands

Rule: port the logic and tests as they are; rewrite only the storage and API edges to Ruleledger's organisation/workspace scoping, access grants and review digest. "Done" means ported, with tests passing against Postgres.

| MVP module | Lines | Ruleledger destination | Status |
|---|---:|---|---|
| `graph/resolve.py`, `graph/compare.py` + tests | 330 | `domain/authority.py`, `domain/values.py`, `persistence/authority.py`, migration 0037 | **Done** (ADR-054) |
| `graph/conflicts.py` (background scan, model judge, self-contradiction) | 653 | `persistence/conflict_scan.py` + worker job; reuses ADR-054 tables | M2 |
| `graph/scope.py` (client scope detection) | 87 | `domain/scope.py` → applicability proposals | M2 |
| `graph/extract.py`, `rows.py` (typed facts from passages and spreadsheet rows) | 552 | extraction prompt v2 producing typed values + kind; row extraction for xlsx | M2 |
| `graph/entities.py`, `split.py` (entity resolution, owner split) | 233 | `domain/entities.py` + `entities`/`entity_aliases` tables (vendors, clients, materials) | M3 |
| `graph/induce.py`, `evolve.py`, `ontology.py` (schema induction and evolution) | 834 | catalog proposals: topics/labels suggested from corpus, owner-approved | M3 |
| `graph/rules.py` (rule lookups for calculators) | 236 | `persistence/rule_lookup.py`: current typed value by catalog label + scope + date | M4 |
| `ingest/parsers/*`, `blocks.py`, `detect.py`, `segment.py`, `metadata.py`, `versions.py` | 2,100 | parity check against `ingestion/documents.py`; port the segmenter, metadata inference, version detection, PDF tables, vision tier for scans | M1 |
| `ingest/triage.py`, `connectors/teams.py` | 336 | `ingestion/triage.py` (decision vs discussion vs noise vs question vs spoof) + message episodes | M5 |
| `ingest/watch.py`, `replay.py` | 272 | watched-folder connector; replay evaluation harness | M1 / M9 |
| `answer/router.py`, `retrieve.py`, `generate.py`, `verify.py`, `card.py`, `pipeline.py`, `escalate.py` | 2,308 | extend `verified_answers`: router, as-of handling, `older_sources`, answer card schema, calculator step, not-covered card with named route | M4 |
| `plugins/*` + `plugins/ap/*` (registry, bindings, 6 calculators + duplicate check, params, roles, loaders) | 1,570 | `capabilities/` registry, `capabilities/ap/`, bindings table, disabled by default per workspace (ORG-02) | M4 |
| `govern/policy.py`, `apply.py` (risk policy, owner of scope, holds) | 307 | risk-based routing on top of `human_review`: high-risk topics and non-owner senders always held | M3 |
| `capture/interview.py` (expert capture) | 444 | `capture/` five-question flow → candidates | M6 |
| `distribute/*` (feed, recall, digest, document-edit drafts, Teams/email channels) | 848 | `distribute/` + change, subscription and acknowledgement tables | M6 |
| `store/answers.py` (answer log, escalations, notifications) | 374 | answer log on `answer_jobs` + `notifications` table | M4 / M6 |
| `core/redaction.py` | 70 | `ai/redaction.py` in front of the gateway (PAN, bank account, IFSC, phone, GSTIN, Aadhaar) | M1 |
| `core/llm.py`, `nim.py` (gateway, caching, cost) | 824 | Ruleledger's `ai/gateway.py` + Bedrock already covers this; port the disk cache keyed by prompt version + input (reproducible builds) | M1 |
| `api/*` (ask, review, changes, conflicts, capture, knowledge, insights, plugins, replay) | 1,740 | FastAPI routers behind `api/authentication.py`, one per module | per module |
| `web/` (Next.js, DESIGN.md) | 6,800 | `frontend/` replaced by Next.js 14 + Tailwind per DESIGN.md, calling the authenticated API only | M7 |
| `tests/` + `eval/` + `synthetic/` + `scripts/run_*` | 12,100 | `tests/`, `evaluation/` (answer key kept outside app code, leakage test) | M9 |
| `ingest/connectors/microsoft.py`, `sync.py` (uncommitted in parent) | 276 | reference only; Ruleledger's connector is further along | not ported |

## 5. Build plan by milestone

Each milestone is one or more branches, with a PR per module, an ADR where a decision is made, tests against Postgres, and a short entry in `docs/engineering/PROGRESS.md`. The order follows dependencies, not calendar estimates.

### M1 — Ingestion parity and AI hygiene
- Format parity: docx, xlsx/csv, pptx, PDF text and tables, html/md/txt, eml, vtt/srt, json chat exports; scanned PDF and image via the vision tier with page locators. Port MVP `test_parsers`, `test_segment`, `test_pdf_text_tables`.
- Structure inference (MVP `segment.py`): canonical blocks → documents → passages with section numbers, so citations point to "SOP v4.0 §5.2".
- Metadata inference (title, version, effective date, owner, document type) with provenance; feeds the source status proposal (current/superseded/draft) for owner approval.
- Version detection: a new revision of a known document links to its predecessor, so "SOP v4.0 supersedes v3.1" is proposed, not guessed.
- Redaction before any model call; extraction cache keyed by (prompt version, model, input digest) so rebuilds are reproducible.
- Watched folder connector for on-prem pilots.
- **Gate:** the MVP's 4-file AP corpus plus format variants ingest with no publication; metadata ≥ 90% correct against the hand-written source index (evaluation side only).

### M2 — Typed knowledge and conflict scan
- Extraction prompt v2: typed value (number, unit, list, enum, date, text), kind, scope hint, effective date. Exact-quote verification stays.
- Change `extract_proposals` so one bad item drops that item, not the whole batch (logged, counted).
- Spreadsheet rows to proposals (MVP `rows.py`) for rate tables, vendor terms and approval matrices.
- Client scope detection (MVP `scope.py`) → applicability proposals.
- Background conflict scan (MVP `conflicts.py`): grouped by catalog label, nearest-neighbour pairing by embedding within scope, model judge for wording differences (advisory, cached), self-contradiction within one source. Results go into `knowledge_conflicts` as open items.
- Corroboration: attach supporting evidence to an existing version instead of publishing a duplicate.
- Practice tips published as linked claims (`practice_of`), never overriding the rule.
- **Gate:** at least 12 of the 15 known AP conflicts detected (evaluation key unseen by app code); 0 outdated rules shown as current.

### M3 — Entities, schema and governance policy
- Entities and aliases for vendors, clients, materials and cost centres; owner merge and split. Alias-set F1 ≥ 0.85.
- Schema induction and evolution as catalog proposals (topics/labels), owner-approved; a second corpus (HR) bootstraps without code changes.
- Risk policy: registered owner per topic and scope; high-risk topics (bank details, payment terms, tax) always held for the owner; changes from non-owners held; spoofed or out-of-scope senders rejected with a reason.
- Review SLAs, reassignment and a full audit export for the review trail.
- **Gate:** the synthetic email set (12 episodes: spoof, noise, forwards, past-effective client change, owner change) routed 100% correctly.

### M4 — AP capability and the complete answer
- Capability registry (MVP plug-ins): per-workspace enablement, bindings from calculator parameters to catalog labels, missing binding = error (no defaults, no hard-coded thresholds).
- AP capability: price tolerance, quantity tolerance, TDS section/rate, approval matrix, MSME due date / payment run, e-invoice applicability, duplicate invoice check; parameter extraction from free text; role routing (who to escalate to).
- Rule lookup: current typed value by label, scope and date, with the version and evidence recorded on every calculation.
- Answer pipeline: router (lookup / calculator / practice / out of scope), as-of and as-known-at, the answer card (rule text with [n] markers, citations, `older_sources` labelled with what superseded them, tip, calculation, route), the not-covered card that names a role and lets the asker escalate, and an answer log.
- ERP/invoice context: a CSV/xlsx invoice and vendor loader now; an ERP connector interface (SAP/Oracle/Tally) defined, implemented when a design partner asks.
- **Gate:** the 160-question AP set run independently: ≥ 95% answer accuracy, ≥ 90% citation accuracy, 92/92 scenario calculations, < 2% outdated answers on conflict questions, ≥ 90% correct abstention with a named route, 0 unsupported answers shown.

### M5 — Meetings, Teams and mail capture
- Triage (MVP `triage.py`): decision, proposal, discussion, question, noise, spoof. Only decisions and proposals become extraction input; everything stays an immutable episode.
- Microsoft Teams channels and chats via Graph (selected channels only, admin-approved, protected-API approval requested from Microsoft), reusing the consent, vault and renewal work.
- Meeting transcripts: Graph transcripts where licensed and consented, plus VTT/DOCX transcript upload; speaker and timestamp locators.
- Outlook shared mailboxes via Graph (selected folders); `.eml` upload for others.
- Slack connector: same interface, built when a design partner uses Slack.
- **Gate:** a synthetic Teams export and meeting transcript produce owner-reviewable proposals with message/timestamp evidence; noise and discussion never reach the review queue.

### M6 — Change distribution and expert capture
- Change feed per workspace: what changed, from what to what, effective when, approved by whom.
- Answer recall: people whose past answers relied on a changed version are notified.
- Subscriptions by topic/client/role, daily digest, acknowledgements with reporting (who has not acknowledged a high-risk change).
- Delivery over Teams (bot/channel) and email, permission-checked at send time.
- Document edit drafts: when a rule changes, draft the edit the still-in-force SOP needs, for the owner.
- Expert capture interview and the escalation → expert reply → candidate loop.
- **Gate:** the replay probes pass 100%; a published change reaches subscribed, authorized users only; revoked users receive nothing.

### M7 — Product interfaces
- Web app (Next.js 14, DESIGN.md): Ask, Review queue, Conflicts, Changes, Sources, Entities, Capture, Analytics, Admin (workspaces, members, sources, authority ranks, capabilities, connectors). Port MVP components; all data from the authenticated API.
- Teams bot (BOT-01): private Q&A with answer cards, feedback, "ask an expert", change notifications.
- Agent API / MCP server: read-only, permission-aware rule lookup for customers' own Copilot or agents (complement rather than compete).
- **Gate:** Playwright smoke tests for each page; the Teams bot runs against a dev tenant with synthetic data.

### M8 — Enterprise identity, security and compliance
- SSO via OIDC/SAML (Entra ID first), SCIM provisioning, server-side role mapping, session management.
- Permission regression suite (ACL-01) across retrieval, answers, history, citations, reviews, delivery and export, including revocation.
- Audit log export; retention and deletion per DPDP Act 2023, including derived caches and embeddings; data processing addendum template.
- Threat model, SBOM, dependency/secret/image scanning in CI, pen-test checklist, security questionnaire answers (SIG Lite / CAIQ style).
- **Gate:** the access matrix passes; deletion removes derived data; the security pack is ready to hand to a buyer.

### M9 — Evaluation, reliability and operations (no live deploy)
- Port the evaluation harness: the 160-question AP set, paraphrases, abstain, adversarial, replay probes, entity aliases, format invariance, second corpus. The answer key stays outside app code and a leakage test enforces it.
- CI: unit + Postgres integration + frontend build + evaluation gates on every PR.
- Load and recovery on staging-equivalent Docker Compose: p95 ≤ 20 s answers under concurrent ingestion, worker restart, backup/restore drill (RPO ≤ 24 h, RTO ≤ 8 h).
- Observability: structured logs, metrics, traces, inference cost per workspace; runbooks; on-call basics.
- AWS deployment kept *ready* (Terraform plan clean, images built, cost model updated) but not applied until the credits arrive.
- **Gate:** the pilot release gate in ENTERPRISE_REQUIREMENTS_V1 §7 met on synthetic data, except items that need a live customer environment.

### M10 — Pilot and commercial readiness (parallel to M4 onward)
- Discovery tracker kept current; target of 10 interviews with AP/F&A operations heads.
- Pilot kit: a demo workspace with the synthetic AP corpus, a side-by-side "stale FAQ vs current SOP, as of two dates" demo against the buyer's current tool, an ROI worksheet (lookup time, exceptions, QC errors from superseded rules), a pilot SOW template and success criteria.
- Pricing validated against interviews (the current ₹2L/month dedicated pilot is a hypothesis).

## 6. Hard rules carried from the MVP into every milestone

No answer-key leakage into app code. No hard-coded rule values: calculators read the current typed value and error if it is missing. Every answer cites approved knowledge only, and abstains otherwise. Never present an outdated rule as current. Retire, never delete. Publishing is one transaction. Reproducible extraction (cache). Authority beats recency; practice never overrides a rule. The core stays domain-agnostic, with AP in a capability module disabled by default. Never compare a new fact against the whole graph. An expert's reply is input, not a rule.

## 7. Explicitly deferred

Live AWS production deployment (credits pending). Slack, SAP/Oracle/Tally live connectors and audio recording/transcription until a design partner requires them. Non-AP departments as a sales motion.

## 8. Open decisions

- Teams protected-API approval and per-tenant admin consent: who files the request, and against which test tenant.
- LLM provider for pilots (Bedrock region and models vs Anthropic API), data residency in India (ap-south-1) and model availability there.
- Licensing of reused MVP code and the synthetic corpus (collaborator permission confirmed by the founder; third-party licences still to review).
- First design partner's ERP and chat stack, which decides the order of M5 and the ERP connector.
