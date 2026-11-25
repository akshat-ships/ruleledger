# Enterprise security, AWS deployment and operations

Proposed architecture v1. Companion to ENTERPRISE_PRODUCT_BLUEPRINT.md, ENTERPRISE_REQUIREMENTS_V1.md and ENTERPRISE_CONNECTOR_SPEC.md. No cloud resources have been provisioned. This is a design baseline, not a certification or a tested production deployment.

## 1. Deployment offering

One portable containerized product, deployed initially into a dedicated AWS environment per customer. Default commercial hypothesis: vendor-managed dedicated AWS account or isolated workload account; customer-owned AWS account is an alternative when required. Customer selects approved region, identity and data policy. Do not promise pooled SaaS, multi-region or on-premises support at initial launch; retain architecture compatibility. AWS silo isolation trades greater infrastructure cost for stronger separation; it does not replace application authorization between departments.

| Environment | Data | Purpose | Availability |
|---|---|---|---|
| Developer | Synthetic only | Local iteration and tests | On demand |
| Staging | Synthetic or separately authorized fixtures | Connector sandbox, deployment and load tests | Business hours / on demand |
| Dedicated pilot | Approved customer scope | Controlled production trial | Agreed pilot support and recovery targets |
| Enterprise production | Contracted data scope | Operational service | Redundant services, recovery drills, negotiated SLA |

Separate accounts/environments, secrets, audit trails, encryption keys and data stores. Never use the current demo database as commercial staging. Region shortlist for an India pilot: Mumbai or another customer-approved region; select only after verifying desired Bedrock model, retention mode, quotas and service availability. No silent cross-region inference.

## 2. AWS topology

```mermaid
flowchart TD
 U["Employees and platform webhooks"] --> L["TLS load balancer and WAF"]
 L --> W["Web and API tasks"]
 W --> D[("RDS PostgreSQL")]
 W --> S["Private S3 evidence"]
 W --> Q["Durable jobs and outbox"]
 Q --> P["Ingestion and sync workers"]
 Q --> A["Answer workers"]
 P --> D
 P --> S
 P --> G["Approved Bedrock endpoint"]
 A --> G
 A --> D
 P --> X["Authorized external platforms"]
```

Public subnets: ingress load balancer and managed outbound infrastructure. Private application subnets in two availability zones: ECS Fargate tasks without public IP addresses. Isolated data subnets: RDS, no public access; encryption and database TLS. S3 private bucket with blocked public access and an appropriate gateway endpoint. Use private Bedrock runtime endpoints and service endpoints as warranted by policy/cost; external connector APIs require controlled HTTPS egress via NAT or approved proxy. Private endpoints are not an automatic guarantee of region residency or model retention; enforce those separately. Network security groups restrict communication to necessary services. Keep external webhook handling distinct from admin and query authorization.

### Initial bill of materials for cost modelling (not sizing commitments)

| Item | Pilot planning configuration | Production evolution |
|---|---|---|
| ECS web | 1 task, 0.5 vCPU / 1 GiB | 2+ tasks |
| ECS API | 1 task, 2 vCPU / 4 GiB | 2+ tasks, auto-scale |
| ECS answer worker | 1 task, 2 vCPU / 4 GiB | Scale by pending work and latency |
| ECS ingestion worker | 1 task, 2 vCPU / 4 GiB | Independently scale CPU/model load |
| ECS sync scheduler/worker | 1 task, 0.5 vCPU / 1 GiB | Leases, scheduled tasks and capacity by backlog |
| RDS | PostgreSQL 16 candidate, 2 vCPU class, 50–100 GiB gp3, single-AZ only for budget pilot if explicitly accepted | Multi-AZ, measured memory/IOPS and storage |
| S3 | 20–100 GiB initial data, versions and lifecycle policies | Scale by ingest and retention |
| Networking | 1 ALB, WAF policies, controlled NAT/egress, planned endpoints | Redundant egress across AZs |
| Jobs | PostgreSQL durable queue; EventBridge schedule triggers | SQS + transactional outbox if needed |
| Bedrock | Usage-based approved models | Quotas/reservation based on measured demand |
| Monitoring | CloudWatch logs/metrics/alarms, tracing, cost alerts | Defined on-call and retention |
| Supporting | ECR, Secrets Manager, KMS, DNS/TLS, CI artifacts, backups | Per-customer governance |

The task list totals 7 vCPU and 14 GiB if all five run continuously. A lower-cost staging/pilot variant may schedule sync work and co-locate roles only after measuring isolation and responsiveness. Validate container memory with the existing embedding/reranker models before sizing. RDS support for required extensions (vector, pg_trgm, btree_gist) must be checked against chosen engine version. Include endpoint/NAT traffic, load balancer capacity units, WAF requests, logs, backups, secrets and KMS in regional calculator estimate; no free-tier assumptions.

## 3. Security design principles

Defend customer data at every boundary: user identity, department and source authorization, infrastructure identity, model input, answer output and retained evidence. Deny access unless authorized; model outputs do not determine permissions. Use current permissions even for historical queries. Treat all documents, attachments, communication and model responses as untrusted data. Keep human publication and privileged administration distinct from ordinary query access.

### Identity and permissions

- Federate customer identities through OIDC or SAML (via a supported identity broker if needed). Validate token issuer, intended audience, expiry and identity signature through maintained libraries. Map issuer/subject and customer group identifiers to internal principals and memberships. Group mapping is admin-controlled; disable access on departure/revocation. No self-asserted role or tenant selection.
- Organisation roles: admin configures workspaces and memberships; integration admin configures authorized sources; owner/reviewer publishes scoped knowledge; employee reads only eligible evidence; auditor has narrowly scoped history access; service identities get independently scoped capabilities. Administrative rights do not automatically confer access to all source contents. Approval for consequential changes can require a distinct reviewer.
- Enforce source access at the retrieval/repository boundary before full-text/vector search, graph expansion, direct rule lookup, calculator parameters or prompt creation. Follow provenance for derived facts and require all necessary evidence to be authorized. Apply the same checks to citations, files, timelines, admin review, answer jobs, recall and exports. Block responses when source ACL state is stale or unknown; recheck before delivery.
- Use explicit tenant-aware repository predicates plus PostgreSQL row-level security as defense in depth, with non-owner application DB roles and transaction-local access context. Design and test policies for all persisted data classes; avoid bypassing controls in background jobs. Service accounts must have narrowly defined purpose and scope. Separate migration credentials from runtime credentials.
- Membership and policy changes invalidate relevant caches and pending query delivery. Cache keys include tenant and authorization context, knowledge version, provider/model policy and prompt version. Use an authorization-aware cache only if benefit justifies complexity; disable raw-response caching for pilot initially.

### Data lifecycle and privacy

Classify sources (public institutional, internal, restricted, highly restricted/excluded); configure source restrictions and appropriate processing policy before ingestion. Minimize raw communication retention, avoid unnecessary attachments and exclude personal channels by default. Encrypt stored content, databases and backups; restricted access to key operations and secrets. Store originals and structured evidence separately with lineage. Use short-lived authorized download links; audit access. No raw prompts, documents, tokens or answers in default application logs. Business audit records are distinct from operational logs and have governed retention. Keep audit access separate and tamper-resistant; export audit history only with authorization.

A source deletion, revoked share or retention request is not necessarily a change in business rule. Immediately restrict unavailable evidence, flag dependent facts for owner review and prevent unauthorized reuse. Approved legal/contractual deletion applies to originals, versions, passages, embeddings, extracted facts, caches, jobs, exports and backups subject to documented expiry/restore procedure. Keep minimal non-content audit metadata only where permitted. Preserve bitemporal history where allowed; no promise of indefinite retention. Customer confirms retention and data handling before onboarding.

### AI safety and model control

One gateway for text, structured and vision inference. Customer policy specifies approved model IDs, data classes, endpoint/region, retention, request limits, retry policy, telemetry and fallback. Workload IAM roles rather than shared static keys. Use Bedrock private connectivity where configured; validate provider retention and region controls for chosen models. Reject calls that are not permitted. Local embedding/reranking stays in customer environment. Treat model output as proposed structured data; validate schemas, source provenance, numeric values, dates, applicability and publication authority. No agent-generated authorization decisions, policy publication or arbitrary external tool actions. Quarantine unsupported input and isolate file conversion with size/resource limits. Human review of consequential changes and unresolved conflicts is mandatory.

### Current-code migration observations

Existing tenant selection and request-level viewer/user fields are demo conveniences, not accepted authenticated identity controls. Replace them before customer onboarding. Current LLM gateway persists redacted prompt logs/cache; redaction is not a substitute for authorized processing or retention control. Separate production logging and cache policies. Current Dockerfile includes demo data and bundled seed assets; create a production artifact without demo corpus, credentials or evaluation data. Review existing replay/admin routes and disable demo-only workflows in commercial environments. None of these observations is a claim of a completed security audit.

## 4. Deployment and software delivery

Infrastructure as code in a future `infra/` directory: reusable modules for network, ECS, registry, database, evidence bucket, key/secret services, monitoring, AI and DNS. Environment/customer manifests reference approved configuration; secrets never committed. Separate protected deployment credentials and roles per environment. CI authenticates using short-lived workload identity, not persistent cloud keys.

Release pipeline: lint/types/unit tests → integration and authorization regression on isolated test data → dependency/image and license review → build pinned images and generate SBOM → publish versioned immutable artifact → deploy staging → run smoke/connector acceptance → approve release → back up data and apply compatible migrations in dedicated task → roll services with health checks → verify and monitor. Use ECS deployment failure detection/rollback; incompatible data migrations require their own approved recovery strategy. Do not run schema migrations simultaneously from application replicas. Production rollout uses incremental, backward-compatible changes and explicit rollback gates.

Customer onboarding: agreement and security review → select account/region and access policy → provision dedicated environment → configure IdP → select approved sources → run pilot baseline and import → owner review → enable users → operate and report. Vendor-managed support access is time-bound, scoped, logged and approved; provide a customer-owned access option when required. Offboarding covers export, connector revocation, deletion, backup retention and final audit handoff.

## 5. Scalability engineering

Keep architecture simple but remove existing single-process assumptions. Persist answer job state; independent worker pools for questions, extraction and connectors. Use leases, idempotent publication and bounded retry with visible failed jobs. Pin query knowledge version to an immutable publication timestamp or materialized snapshot; test consistency across version changes before shortening DB transactions. Never hold DB connection across expensive model calls once snapshot correctness is established. Re-check current authorization before result delivery. Keep per-process connection budgets under database capacity; evaluate a pooling proxy only if measurements justify it.

Use bounded retrieval candidates and reranking; benchmark multilingual and cross-domain quality before changing models. Cache only safe deterministic work or properly scoped results. Schedule/batch ingestion and model calls where allowed; backpressure and quotas protect interactive asks during imports. Allocate worker resources to measured queue age, CPU/memory, model throttling and request rate rather than number of registered users alone. Load testing scenarios: 10/25/50 active sessions at agreed arrival rates; cold and warm answers; concurrent import and knowledge publication; connector recovery; model outage; database restore. Record p50/p95, throughput, error fraction, queues, DB pool utilization, AI cost, and correctness. Scale based on data, not arbitrary microservice adoption.

## 6. Reliability and support

| Signal | Response |
|---|---|
| API latency/errors | Alert, inspect traces, scale or rollback if release-related |
| Worker queue age / failures | Investigate cause, safely retry or hold, report backlog |
| Connector lag / expired permission | Restrict affected evidence, reconcile and notify admin |
| AI throttling or outage | Bounded retries, approved fallback only, degrade to safe unavailable/abstain |
| Database capacity / storage | Alert before exhaustion, scale based on observed metrics |
| Rising spend | Notify budget owner, limit batch intake and nonessential tasks |
| Security/authorization anomaly | Restrict affected access, preserve appropriate audit evidence, incident response |

Pilot proposed recovery RPO <=24h, RTO <=8h, tested rather than promised. Enable automated backups, versioning and periodic restore into isolated authorized environment; validate graph/evidence consistency and reapply revoked access/deletion obligations before reopening. Production target requires Multi-AZ RDS and redundant ECS services plus documented DR decisions, measurable uptime and staff coverage. Multi-AZ is not a separate backup or full disaster recovery. Define incident severity, escalation contacts, support window, communication and postmortem. Schedule maintenance and dependency/model updates with customer notice as required.

## 7. Release gates and evidence pack

Before confidential data: signed pilot scope and data processing terms; ownership and source access confirmed; independent security review; authenticated identity and authorization tests across all read/derived-data/delivery paths; approved AI/model policy; no raw sensitive logging; encryption/secrets controls; tested revocation, retention/deletion and restore; separate environment; incident owner and escalation. Any unresolved critical access or data protection failure blocks pilot.

Before production contract: agreed workload and performance report; backup recovery drill; change/release policy; customer support and SLA terms; documented subprocessors and data flow; operational monitoring and audit export; approved pricing and usage assumptions. Confirm contractual and jurisdiction-specific requirements with qualified counsel and customer security. Do not claim SOC 2, ISO 27001 certification or legal compliance until independently established. Prepare a prospect-facing architecture diagram, data-handling summary, access policy matrix, security questionnaire, test report and recovery plan; distinguish planned vs implemented controls.

## 8. Inputs to financial model

Model distinct staging, dedicated pilot and HA production environments. Specify AWS region, task hours, CPU/memory, RDS instance/storage/backup, S3 retention, ALB/WAF, NAT/endpoint count and transferred GB, logs, secrets, KMS, container registry, DNS, inference tokens by task and model, OCR pages, transcription minutes, support hours, security audit and onboarding labor. Include licenses, taxes and FX separately. Obtain regional official quotes before pricing; use conservative scenario assumptions and show sensitivity. No AWS spend authorization is implied by planning.

## Official references

- [AWS SaaS tenant isolation models](https://docs.aws.amazon.com/wellarchitected/latest/saas-lens/full-stack-isolation.html), [AWS multi-tenant architecture guidance](https://docs.aws.amazon.com/solutions/multi-tenant-architectures-on-aws/).
- [Fargate task networking](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/fargate-task-networking.html), [ECS deployment failure detection](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/deployment-failure-detection.html).
- [Bedrock private endpoints](https://docs.aws.amazon.com/bedrock/latest/userguide/vpc-interface-endpoints.html), [retention settings](https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html).
- [RDS PostgreSQL extension versions](https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-extensions.html), [RDS Multi-AZ failover](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.MultiAZ.Failover.html).
