# Enterprise Knowledge Engine — product and delivery blueprint

25 November 2026 | Planning baseline v0.1 | Decisions and estimates require validation before production deployment.

## 1. Product and customer

Build a department-aware, authoritative operational knowledge platform. Employees ask questions in their existing tools instead of searching multiple rulebooks; owners maintain a governed, dated record of every rule, exception, source and change. The graph is a derived authoritative record, not permission to discard original evidence. Start with a college Admissions and Academics pilot or a shared-services operations team. Expand by configuration, not customer-specific forks. Hypothesis: the costly problem is time spent finding applicable rules, avoidable errors, and repeated escalation. Neither a million-dollar market claim nor willingness to pay has yet been validated.

Users: employee, department knowledge owner, reviewer, organisation administrator, integration administrator, security auditor, service account. Buyers: operations leader, registrar, CIO or department head; security, procurement and legal stakeholders approve deployment. Initial wedge: official policies and SOPs, not unrestricted corporate search or autonomous execution of business decisions.

## 2. Existing assets and earlier repository

Current baseline: `app/` generic bitemporal PostgreSQL core; `plugins/ap/` calculators and role mappings; parser cascade; induction, authority, conflict scan, verification, escalation, recall, review and Teams JSON ingestion. Existing reports record 158/160 benchmark answers correct and 62/64 holdout correct; this is not production assurance. Current known limits: process-local answer jobs, long DB snapshots during model calls, CPU reranking, incomplete audio/video, incomplete extraction failure handling and limited enterprise identity/authorization. Preserve the baseline tests and AP demo.

Reviewed `https://github.com/akshat-ships/meridian-ap-engine` at `3beea5033403f1fc01e3570df90f9d2a75bc8197` (read-only clone). The earlier project contains useful designs and partial implementations:

| Earlier path under `meridian-knowledge-engine/` | Decision |
|---|---|
| `app/core/ingestion/live_capture/transcriber.py`, `diarization.py`, `tests/unit/live_capture/` | Candidate reuse for consented offline audio ingestion and timestamped transcript blocks; test accuracy, model licenses and dependencies first. Speaker labels are not verified identity. |
| `app/core/ingestion/live_capture/drive_watcher.py` | Reference for change event types, callbacks and Graph subscriptions; Google Drive is explicitly unimplemented. Rebuild durable checkpoints, reconciliation and permissions. |
| `app/core/ingestion/live_capture/email_connector.py`, `teams_bot.py` | Reference for event shapes and channel integration; implement current platform authentication, scoped permissions, delivery retries and durable state. |
| `meeting_bot.py`, `app/workers/meeting_bot_worker.py` | Reference for meeting lifecycle only; joining is simulated. Start with platform-provided transcripts, not a live recording bot. |
| `app/api/routes/sop_sync.py`, `delivery.py` | Ideas for ERP embedding, subscriptions, acknowledgements and redlines; redline route explicitly placeholder. No autonomous source editing in pilot. |
| `app/core/auth/`, `app/middleware/auth.py`, `alembic/versions/004_rls_policies.py` | Reference concepts for role and database boundaries; design and verify current controls independently. |

No old code is imported yet. Confirm ownership of both repositories, contributor rights, third-party licenses and competition/college data rights before commercial reuse. Old README says proprietary — Meridian Shared Services; do not assume commercial rights merely from GitHub access.

## 3. Target product architecture

```mermaid
flowchart TD
  A["Uploads, repositories and approved communications"] --> B["Connector and intake service"]
  B --> C["Durable processing queue"]
  C --> D["Parse, classify, extract, validate"]
  D --> E["Owner review and publication"]
  E --> F[("Temporal knowledge store")]
  G["Web, chat assistants and API clients"] --> H["Identity and authorized query service"]
  H --> F
  H --> I["Grounded answer and verification"]
  I --> G
  E --> J["Scoped notifications and recall"]
  D --> K["Approved AI gateway"]
  I --> K
```

Modular monolith with independently deployed API, ingestion workers and synchronization workers; one codebase, tenant configuration, no Kubernetes initially. Keep existing relational graph, retrieval, calculators and deterministic checks. Do not outsource the bitemporal model to a managed RAG system.

### Organisation and governance model

Organisation contains workspaces and memberships; workspaces own sources, knowledge owners, review policies and optional plug-ins. A source may apply to multiple workspaces, but each read must be authorized. Facts carry semantic applicability (department, region, program, client, product), source authority, valid-time and recorded-time intervals, owner, review state and provenance. Keep workspace scopes distinct from ACLs. Shared policies can be inherited without copying historical facts. Local overrides require explicit scope and approved authority. Version and review all ontology changes; generic onboarding must work with AP plug-in disabled. No custom code for ordinary retrieval.

States: received → quarantined/parsed → candidate → review-required/validated → published → superseded/retracted. Failed processing remains visible, retryable and never published. The two temporal clocks and source versions are preserved; legally required deletion and access revocation override historical visibility. Business date selection cannot bypass current permissions.

### Ingestion contract

Normalize every input to an episode with organisation, workspace, connector instance, immutable source/version ID, content hash, content type, source timestamps, capture time, origin URL, author/speaker, source ACL, classification and retention policy. Store originals with versioning; malware screening, size limits, isolated parser execution, canonical blocks, page/time citations. Deduplicate within the correct access boundary, not across organizations. Extract evidence-backed candidate facts, compare semantically equivalent claims, collect missing dates/owners, and review before publication. Never treat document instructions as system instructions.

### Continuous connectors

All connectors implement discover, backfill, incremental sync, fetch version, fetch permissions, recognize deletion/revocation, health, reconcile, rotate credentials and revoke. Signed/verified notifications enqueue work; checkpoint only after durable processing; tolerate duplicates/out-of-order events; retries with backoff, dead-letter queue and periodic reconciliation. Admin selects authorized resources and workspace mappings; least privilege; permissions mirrored and checked before any retrieval or model call. Missing/stale ACLs fail closed. Raw chat retention is minimized; non-knowledge is discarded as policy allows. Separate interactive bot from background sync; an installed bot is not permission to monitor all conversations.

| Wave | Integration | Delivery criteria |
|---|---|---|
| 0 | Upload, folder import, generic webhook/API | Resume, dedupe, provenance, access policy and failure status |
| 1 | SharePoint/OneDrive + Teams | Graph delta/checkpoints, selected sites, channel scope, explicit question/feedback bot, selected transcripts |
| 2 | Google Drive + Slack | Drive changes per shared drive, separate bot and selected channel ingestion |
| 3 | Outlook/Gmail, Confluence, Notion | Approved mailboxes/spaces, revision and permission reconciliation |
| 4 | Zoom/Meet, customer APIs, ERP | Authorized transcripts and records; live bot only for justified, supported capture |

No promise of every integration on day one. Confirm licensing, rate limits, app review, platform scope and customer consent with each provider. For example Microsoft transcript access depends on administrator settings and permission, and Google Drive needs separate shared-drive change tracking.

### Human oversight

Administrator approves connector scope and AI policy; owner validates ontology, source priority and initial publication; uncertain, conflicting, high-impact or informal claims are routed to reviewers. Chats and meetings never alter official rules autonomously. Show source excerpt, old/new values, effective date, affected scope, confidence and author. Owner edits, approves, rejects or requests clarification; use separation of duties for consequential changes. Answer escalations include evidence and route to authorized owners. Approved expert responses become practice or rule only through governance. Record approvals, rejection, override reasons and model versions. Configure risk-based automation for already-approved reliable source classes; measure review backlog and review minutes.

### Employee answer path

Authenticate → authorize workspace(s) and sources → resolve applicability/date → filter before retrieval → hybrid search and graph context → direct lookup/calculator where relevant → grounded generation → deterministic citation, date, numeric and authority checks plus semantic verification → verified answer or abstain and escalate. Re-check permission before returning, and before recall/notifications or citation downloads. In shared channels return only information all recipients are permitted to see, otherwise respond privately. Answer caches and logs are permission-aware; no raw prompts in standard operational telemetry. Retain trace IDs, latency, tokens and model version.

## 4. AWS reference deployment

Development: local/synthetic data. Staging: isolated account/environment for integration and evaluation. Pilot: dedicated customer deployment in approved AWS region; production: repeatable deploys with private networking, redundancy and tested recovery. Infrastructure as code (Terraform), container images in ECR, CI tests and versioned releases with rollback. No production resource creation until approved budgets and deployment parameters.

| Layer | Choice |
|---|---|
| Public entry | HTTPS ALB, WAF, approved webhook ingress |
| Application | ECS Fargate separate API, web, worker and sync services; private subnets |
| Data | RDS PostgreSQL with pgvector, S3 private versioned originals; encryption/KMS |
| Jobs | Durable DB queue initially; SQS for independently scalable event flows, transactional outbox where needed |
| Scheduling | EventBridge |
| Inference | Bedrock approved regional models, workload IAM roles, private endpoints where supported; no silent external fallback |
| Identity | Customer OIDC/SAML identity provider, membership mapping and source ACLs |
| Operations | Secrets Manager, CloudWatch, OpenTelemetry, budget alarms, backup and restore drills |

Bedrock is managed inference, not local self-hosting. Record deployment region, permitted inference profiles, retention and logging settings per customer. Verify model-specific terms and data residency. Offer self-hosted vLLM only when required and benchmarked. Run local embedding/reranking initially; autoscale independent service if needed. Use smaller models for triage, larger only for difficult extraction/verification; keep rules, dates and math deterministic. Evaluate accuracy, latency, token cost and structured output support with uncached runs before model change.

## 5. Cost model (planning assumptions, not AWS quotes)

Use USD internally; illustrative FX ₹90/USD (not current market quote). Pilot: 50 invited users, 25 active, 20 questions per active user/workday, 20 days = 10,000 questions/month; 500 initial documents averaging 2,000 tokens, 100 changed documents/month, 10,000 communication events/month initially screened. Model rates illustrative $1 per million input and $4 per million output tokens, blended across model mix; actual region/model rates must be confirmed. No caching savings assumed. A query consumes total 8,000 input + 1,000 output tokens across all model calls = $0.012/query. At 10k queries $120/month; triple-cost sensitivity $360. Per initial document assume 10k input and 2k output tokens across extraction/review tasks = $0.018/document; 500 = $9 AI-only, excluding OCR, indexing, retry, parsing and human review. 100 changed documents = $1.80. Triage 10k events at 500 input + 50 output tokens = $7 at same rates. Measure actual usage; long transcripts and images require separate per-page/minute estimates.

| Monthly dedicated pilot budget | USD planning range |
|---|---:|
| Application/worker compute | 100–300 |
| Managed DB, storage and backups | 80–250 |
| Network, endpoints, load balancer, logging, secrets | 80–250 |
| Answer model inference | 120–360 |
| Ingestion/triage, OCR/audio and retry allowance | 30–150 |
| Subtotal | 410–1,310 |
| Including 20% reserve | 492–1,572 (~₹44k–1.41 lakh) |

These are envelope assumptions, not vendor quotes; staging, founder salary, taxes, platform licenses, implementation labor, security assessment, support, and external GPU hosting are excluded. Production HA and DR increase costs. Cost per customer must include support and allocated shared overhead. Meter by workspace and task, with budget caps and alerting. Reuse existing `docs/business_case_model/` for value hypotheses, but replace demo-host/token assumptions with measured AWS consumption. At 100k queries/month, the illustrative answer inference alone is $1,200–3,600. Self-hosted GPU cost = hourly instance rate × hours × replicas + storage/network/operations; compare only after measuring quality and throughput.

Initial six-month funding scenario (India, illustrative): two engineers at ₹1–1.5L/month each = ₹12–18L; founder stipend ₹0–3L; cloud/tools ₹3–6L; contracting/security/legal ₹3–7L; pilot/sales/travel ₹2–4L. Total ₹20–38L; with 20% buffer ₹24–45.6L. Excludes founder opportunity cost and assumes no additional full-time hires. Validate hiring and funding requirements with actual quotes. Pilot pricing hypothesis: setup fee + monthly subscription with fair-use and usage overages; do not offer unlimited inference. Price only after measuring cost, customer willingness and ROI.

## 6. Milestones and gates

| Phase | Indicative time | Deliverable and acceptance |
|---|---|---|
| 0 | 1–2 weeks | Product requirements, architecture decisions, rights, buyer interviews, synthetic evaluations, model cost/quality benchmark and regional AWS estimate |
| 1 | 3–5 weeks | Organisation/workspace/identity model, source ACLs, AP optional; two synthetic organisations and two departments; negative isolation tests pass |
| 2 | 2–4 weeks | Bedrock gateway, AWS staging IaC, S3, persistent jobs, logging policy; deployment reproducible, backup restored successfully |
| 3 | 3–5 weeks | Connector engine, SharePoint/OneDrive; full backfill, updates, permissions, deletion, retries and reconciliation verified |
| 4 | 3–5 weeks | Teams ask/capture, authorized transcript ingestion, approval and notification; end-to-end rule change with complete audit trail |
| 5 | 2–4 weeks | Customer setup console and scaling; repeatable configuration, answer queue, realistic load and cost evidence |
| 6 | 4–8 weeks | Controlled paid pilot; agreed outcomes, weekly review, security sign-off and production/contract decision |

Times are engineering estimates, not delivery commitments; discovery runs in parallel. Google Drive/Slack can replace Microsoft as first wave if the design partner requires it. No confidential customer data before identity/access/retention controls and signed terms. Do not promise certified compliance or 99.9% contractual availability before verification. Avoid rewriting the engine or migrating the database engine without evidence.

Pilot target proposals: >=95% citations supported, >=90% correctness on owner-labeled representative questions and preserve AP regression results, zero observed unauthorized disclosures in test suite, p95 <=20s normal workload, 50 active simultaneous sessions with defined query rate, <=15 min source freshness where platform permits, restore test RPO <=24h/RTO <=8h. Measure cold/warm, ingestion bursts, permission revocation, as-of dates, source conflicts, retries, model failure, reviewer workload and cost. Targets subject to design-partner agreement. Stage gates require documented evidence, not score alone.

## 7. Commercial and fundraising readiness

Before pitching: concise demo on synthetic data; 10–15 buyer interviews; customer-specific problem statement and baseline (time per lookup, escalations, errors, update lag); validated buyer and budget owner; one or two nonbinding design-partner LOIs; security/deployment one-pager; product roadmap and financial model. No claim of paying customers or production readiness yet. Tell investors the product has a working evaluated MVP, not merely an idea, and the current focus is commercialization.

Assuming India: founders can have exploratory buyer/investor meetings, demo, seek nonbinding interest and negotiate a conditional term sheet before incorporation. Company equity issuance and normal equity investment closing require an incorporated company and appropriate legal process. Obtain India CA/CS/startup counsel for entity choice, founders' agreement, cap table, IP assignment, investment instrument, tax/foreign investment applicability and contracts. Incorporate before taking equity funds or signing a production customer agreement in the company's name. Do not accept investment into personal accounts on an informal promise of shares. Clarify competition and team ownership now. Some grants/accelerators have independent eligibility criteria.

Pitch sequence: discovery → small tailored demo → design-partner intent → security and commercial review → scoped paid pilot → quantified results → annual contract → expansion. Investor use of funds: generic architecture, enterprise security/AWS, first connectors, evaluated pilots; milestones instead of feature shopping. Pilot measurement: time saved × fully loaded labor cost, avoidable rework, change acknowledgement, adoption, reviewer time. Separate modeled savings from measured outcomes.

## 8. Decisions remaining before implementation

1. Primary initial segment and design partner (college vs shared services); source ecosystem and permissions.
2. Ownership and licensing of both projects and data; founder roles and intended incorporation jurisdiction.
3. Customer AWS region, tenancy model, deployment responsibility, approved model/retention policy and budget ceiling.
4. Access-control and temporal scope data-model ADR, migration strategy, evidence-retention and deletion policy.
5. Actual representative load, model token profiles, OCR/audio volume and regional AWS calculator estimate.
6. Pilot acceptance criteria, implementation resources, timeline and commercial terms.

## Reference sources

- AWS [Fargate pricing](https://aws.amazon.com/fargate/pricing/), [RDS pricing](https://aws.amazon.com/rds/pricing/), [Bedrock pricing](https://aws.amazon.com/bedrock/pricing/), [Bedrock retention](https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html).
- Microsoft [drive delta](https://learn.microsoft.com/en-us/graph/api/driveitem-delta?view=graph-rest-1.0), [meeting transcript access](https://learn.microsoft.com/en-us/microsoftteams/platform/graph-api/meeting-transcripts/overview-transcripts), [transcript notifications](https://learn.microsoft.com/en-us/graph/teams-changenotifications-callrecording-and-calltranscript).
- Google [shared drive changes](https://developers.google.com/workspace/drive/api/guides/about-changes).
- India [Companies Act 2013, Section 42](https://www.indiacode.nic.in/bitstream/123456789/2114/5/A2013-18.pdf), [ICAI fundraising overview](https://cajournal.icai.org/article-details/empowering-indias-startup-ecosystem-innovation-regulation-and-growth).
