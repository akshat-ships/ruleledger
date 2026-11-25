# Legacy module assessment and migration gates

Reference baseline: parent repository commit `3b8eaad5196aaa1012e52c83547e05f24edab22e`. Prior repository reviewed at `3beea5033403f1fc01e3570df90f9d2a75bc8197`. This is a targeted architecture review, not a line-by-line production audit or a guarantee of correctness.

| Legacy module | Decision | Product acceptance gate |
|---|---|---|
| `app/store/facts`, models, history | Preserve dual clocks and provenance semantics; adapt organization/workspace/source identity | Temporal correction, future dates, as-known-at and scope tests |
| `app/graph` | Port extraction, schema induction, entity resolution, authority and conflicts | Independent multi-domain fixtures; ambiguous authority review |
| `app/ingest/parsers`, segmentation and metadata | Port format cascade and canonical blocks | Document quality/error visibility, consented audio later |
| `app/ingest/intake`, jobs, worker | Adapt durable intake/jobs and retain idempotency; replace local-only storage | Stable source/revision identity, ACLs, leases and restart recovery |
| `app/answer` | Preserve hybrid retrieval, direct lookups and verifier semantics | Baseline regression, scope/temporal accuracy, supported citations, abstention |
| `app/core/llm` | Preserve gateway abstraction, redesign provider policy and telemetry | Bedrock benchmark, approved region/retention, no unauthorized fallback |
| `app/core/embed`, rerank, store search | Preserve candidate ranking approach initially | Measured retrieval quality and latency across domains |
| `app/govern`, capture | Preserve review and expert capture concepts, require authenticated owners | Risk-based review, versioned approval and audit |
| `app/distribute` | Preserve change feed, recall and digest concepts | Authorized recipient checks, durable delivery and change consistency |
| `app/api`, frontend | Build production interfaces around verified identities and workspace membership | End-to-end scope and role acceptance, persistent answer jobs |
| `plugins/ap` | Optional reference domain, never default dependency | Generic onboarding with plugin disabled; AP regression |
| Earlier repo connectors/transcriber | Reference only; selectively evaluate tested components | Approved scope, durable sync, transcript accuracy and license review |
| Evaluation and tests | Migrate reusable tests and permitted synthetic fixtures | Reproducible benchmark and independent owner-labeled pilot set |

Recorded legacy performance: 158/160 on controlled AP evaluation, 62/64 holdout, 159/160 strict citations; 20/20 abstention-set questions not answered; 22/22 replay checks; unrelated second corpus 10/10. These results are promising but limited by small and domain-specific evaluation, cached grading run, incomplete judge calibration and scalability constraints; no production or competitive result is established. Legacy load test reported p95 > 40 seconds on Railway at small concurrency. New architecture must prove performance and security, not assume it inherits them.

Core risks: long database snapshots during inference, answer jobs in process memory, local evidence files and demo-oriented configuration, incomplete extraction failure handling, tenant-wide schema/default AP, missing document-level enterprise authorization, live integration gaps. These are migration priorities, not reasons to discard temporal engine.

Fresh local offline subset on 25 November 2026: 249 passed, 1 failed, 1 deselected. The failure was SDK client construction in the current environment because its configured SOCKS proxy requires `socksio`; no live model calls or live database tests were requested. This is not a clean full-suite baseline: resolve dependency/environment mismatch and establish isolated DB validation before porting.

Migration order: establish generic model and evidence contracts; preserve dual-clock invariants; build verified identity and authorization enforcement; add persistent processing, storage and model gateway; then port query/governance/distribution; implement first live connector and assistant. Do not point new code at the legacy hosted DB. Every port requires a source reference and regression test. Keep compatibility with legacy evaluation where data permissions allow.
