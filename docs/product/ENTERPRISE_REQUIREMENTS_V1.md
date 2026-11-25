# Enterprise Knowledge Engine — requirements and design baseline

Status: proposed v1, 25 November 2026. Companion to [Enterprise Product Blueprint](ENTERPRISE_PRODUCT_BLUEPRINT.md). This is a planning specification, not a claim of implemented capabilities. Product scope is approved in principle; customer-specific decisions remain open.

## 1. Product contract

An organisation can connect authorized knowledge sources, assign ownership and applicability, maintain an authoritative dated knowledge base, and obtain verified answers through its existing workflows. The service must preserve evidence and distinguish official rules from recommendations, unresolved proposals and informal practices. No developer-written domain code is required for ordinary policy retrieval. Optional calculators may be installed independently.

First design-partner scenario: two college departments (Admissions and Academics), with shared institutional policies. Alternative: finance shared services using existing AP capability. Microsoft-first integration is the default planning assumption; switch to Google-first if discovery shows that is the customer's actual environment. Not in pilot: arbitrary enterprise app coverage, autonomous policy decisions, automatic source edits, live meeting recording across all platforms, custom ERP transactions, self-hosted GPU commitments or multi-region active-active deployment.

## 2. Personas and journeys

| Persona | Outcome | Interface |
|---|---|---|
| Organisation admin | Provision organisation, invite users, map groups, configure policies | Admin console |
| Integration admin | Connect approved resources and map them to workspaces | Source catalog and connection health |
| Knowledge owner | Maintain rules, scope, dates, authority and review backlog | Governance dashboard |
| Reviewer | Inspect evidence, approve/reject/amend a candidate within assigned scope | Review queue or private action card |
| Employee | Ask, cite, inspect history, flag incorrect answers and request help | Web, Teams or Slack |
| Auditor | Examine authorized publication and security history | Read-only audit views |
| Service identity | Query or submit knowledge through scoped credentials | API |

Onboarding: create institute, configure identity/groups, create Admissions and Academics, assign owners, select repositories and channels, import approved historical versions, inspect failures, approve discovered topics and authoritative sources, validate owner-labeled queries, enable pilot users. Admin should see the status of every step and be able to resume without reimporting everything.

Everyday use: an employee asks about a scholarship deadline; eligible institutional and Admissions sources are consulted, with Finance evidence only if authorized. An owner changes the deadline in an official document; synchronization records the new revision, extraction produces a candidate, approval publishes a dated rule, and authorized users receive a change notification. A previously answered question can be recalled without disclosing information to recipients who have since lost access.

## 3. Prioritized functional requirements

P0 = pilot gate. P1 = after baseline or when contractually necessary. P2 = expansion. All requirements need automated or documented acceptance evidence.

| ID | Priority | Requirement | Acceptance evidence |
|---|---|---|---|
| ORG-01 | P0 | Tenant and named workspaces, shared source assignments, membership administration | Two organisations and two departments on synthetic corpus; no domain code changes |
| ORG-02 | P0 | Disable AP by default on new workspaces; configure optional capabilities | Admissions questions without AP terminology; AP regression baseline unchanged |
| ID-01 | P0 | SSO identity and service identities; server-side role and workspace mapping | Revocation and role changes respected; access matrix coverage |
| ACL-01 | P0 | Source permissions enforced through retrieval, facts, history, citations, reviews, delivery and export | Automated authorization regression suite, including revoked memberships |
| ING-01 | P0 | Manual upload and selected repository backfill; status per source version | Restart resumes; duplicate ingestion produces no duplicate publication |
| ING-02 | P0 | Parser coverage with quarantine, evidence locators and explicit error states | Mixed-format corpus; unsupported and failed files visible, not published |
| ING-03 | P0 | Incremental synchronization including revision, removal and ACL updates | Replay fixture plus authorized sandbox integration tests |
| ING-04 | P1 | Local OCR and consented offline audio transcription | Timestamp/page locators, error handling, accuracy and cost measurements |
| KB-01 | P0 | Separate valid time, transaction time, scope and authority | Historical queries and future-date updates match owner-approved fixtures |
| KB-02 | P0 | Reviewable ontology and source hierarchy | Bootstrap and evolve both departments without global schema churn |
| KB-03 | P0 | Explicit source provenance and multiple supporting sources | Evidence lineage visible and permission-aware |
| GOV-01 | P0 | Risk-based human approval, review assignment and audit | Informal rule claim remains unpublished until authorized owner action |
| GOV-02 | P0 | Conflicts and correction workflow | Contradiction presented with scope/date/source and explicit resolution |
| GOV-03 | P0 | Expert escalation linked to unanswered question | Approved response becomes practice/rule by governance, not automatically |
| ASK-01 | P0 | Scoped answers, citations, history and abstention | Owner-reviewed representative set and unchanged AP regression threshold |
| ASK-02 | P0 | Persistent cancellable answer jobs | Restart/reschedule preserves state, jobs expire under retention policy |
| ASK-03 | P1 | Optional deterministic workspace calculator capabilities | Domain fixtures and exact graph-bound parameter version recorded |
| BOT-01 | P0 | One interactive channel assistant (Teams or alternative per pilot) | Authenticated private Q&A with verified citations and feedback |
| BOT-02 | P0 | Capture selected channel messages as candidate knowledge | Approved channel scope, irrelevant chat filtered, owner reviews rule proposal |
| BOT-03 | P1 | Authorized meeting transcript ingestion | Speaker/time evidence and review; no recording without authorization |
| BOT-04 | P1 | Additional channels, notifications, acknowledgements | Permission-aware distribution and opt-in configuration |
| OPS-01 | P0 | AWS reproducible deployment, backups, monitoring, scoped AI policy | Staging install and restore, no unapproved inference, metered workload |
| OPS-02 | P0 | Audit, retention, access revocation, deletion | Dedicated tests including derived evidence/caches and recovery procedures |
| OPS-03 | P0 | Independently scale ingestion and answers | Documented representative concurrent load without publication inconsistency |

## 4. Logical data model — proposed migration target

Reuse current `tenant_id` as the organisation partition initially. Add first-class `workspace_id` or equivalent explicit relationship to knowledge ownership, never reinterpret `client_scope` as access permission. New entities below are conceptual, not finalized SQL names; migration must preserve existing identifiers and temporal history.

| Entity | Main relationships and attributes |
|---|---|
| Organisation | Immutable id, settings, region, deployment policy |
| Principal | Verified identity provider issuer/subject, user or service, organisation |
| Group / Membership | Organisation group and workspace role assignments, lifecycle |
| Workspace | Organisation, parent optional, visibility, owner group, review policy |
| Connector instance | Organisation, provider, secret reference, authorized resources, health |
| Source resource | Connector and provider-stable id, origin, workspace ownership, classification |
| Source assignment | Source to workspace applicability mapping; sharing is not an ACL grant |
| Source revision | Resource id, provider revision, content hash, time, ACL version, episode reference |
| Source access grant | Source resource or revision, authorized group/principal, validity, sync state |
| Episode / Source / Passage | Existing canonical evidence objects, mapped to source revision; locator |
| Knowledge schema | Versioned ontology at workspace or explicitly shared namespace |
| Fact / fact version | Stable rule identity, scope, existing dual clocks, value, publication state |
| Fact evidence | Fact version to source passage, support type and extraction provenance |
| Review / decision | Proposal, owner assignment, decision, rationale, actor, time |
| Published knowledge version | Immutable publication version, atomic fact changes and outbox event |
| Query job / answer | Principal, authorized scope, pinned KB version, evidence, expiry, result |
| Audit event | Actor, action, target, result, policy version, timestamp, correlation id |

Partition business applicability, permission, provenance and temporal validity independently. A shared rule can apply to multiple workspaces without assigning every member access to the origin. Derived facts require at least one authorized sufficient evidentiary path; combinations that depend on multiple sources require permission for all necessary evidence. If unavailable, abstain without exposing the reason or restricted metadata. Keep inferred and approved types explicit.

## 5. Architecture decisions for implementation review

| ADR | Proposed decision | Why | Open validation |
|---|---|---|---|
| 001 | Evolve current FastAPI/Postgres modular monolith | Preserve evaluated engine and minimize rewrite | Baseline migration and performance |
| 002 | Customer-dedicated AWS pilot | Clear operational ownership and simpler isolation | Customer account vs vendor account; cost and region |
| 003 | Organization and workspace separate from scope | Independent access, ownership and business applicability | Membership model and shared policies |
| 004 | Provider-abstracted Bedrock gateway | Enterprise-approved inference, replaceable models | Structured output, retention, quotas, quality and cost |
| 005 | S3 evidence storage + Postgres graph | Durable originals and transactional publications | Retention, residency, deletion |
| 006 | Durable DB job queue first, outbox to external queue only as needed | Simpler consistent processing | Load test, retry and lease recovery |
| 007 | Connector framework, not platform-specific ingestion | Common provenance, permissions and checkpoints | Platform sandbox and limits |
| 008 | Transcripts before meeting bots | Lower operational and consent complexity | Customer permission and transcript availability |
| 009 | Read-only integrations for pilot, explicit owner publication | Prevent unauthorized policy updates | Customer approval workflow |

## 6. Migration and verification sequence

1. Freeze a read-only reference baseline: current commit, existing evaluation reports, synthetic corpus and tests. Separate demo environment from commercial staging.
2. Establish isolated test database and synthetic identities for two organisations, shared and restricted workspaces. Map existing demo tenant to a single AP workspace using additive migrations.
3. Implement centralized authenticated policy context and repository access enforcement; review compatibility with API, worker, cache, source download and distribution paths. Do not carry client-supplied viewer identity into production authorization.
4. Generalize ontology lifecycle, owner routing and plugin activation per workspace. Preserve historical facts and source IDs. Verify migration on disposable snapshot; document rollback and backup restore before production.
5. Introduce source identity/revision/ACL records, durable processing states, explicit failures and model policy. Add S3 and independent worker processes behind existing interfaces.
6. Prove synthetic end-to-end flow before real customer data. Add first connector, then channel integration and transcript workflow. Retain legacy tests and extend multi-domain gold sets.

No migration of existing hosted data, production deployment, cloud purchases or application edits are authorized by this specification alone.

## 7. Pilot release gate

| Area | Evidence needed | Proposed target |
|---|---|---|
| Business value | Pre/post lookup time, escalations, erroneous decisions | Agreed with partner before trial |
| Genericity | Two departments + unrelated synthetic organisation | No custom domain code for ordinary questions |
| Accuracy | Owner-labeled independent held-out set | >=90% correct, >=95% supported citations; AP regression protected |
| Authorization | Cross-workspace, cross-organisation and revocation tests | No unauthorized disclosures observed; unresolved failures block release |
| Change correctness | Document revision, scheduled effective date, correction, rollback/recall | All scripted temporal scenarios pass |
| Load | Cold and warm query latency with ongoing ingestion | p95 <=20s under agreed load; report true request rate and failure fraction |
| Freshness | Measured event-to-ready and approval-to-publication | <=15 min connector freshness where supported, report manual review lag separately |
| Reliability | Queue retry, forced restart, backup restoration, monitoring | Recovery demonstrated; proposed pilot RPO <=24h, RTO <=8h |
| Cost | Metered AI task and cloud consumption | Within agreed pilot budget; no unapproved fallback |
| Legal / operations | Signed scope, permitted data, IP ownership, support contacts | Complete before production use |

## 8. Commercial discovery and next decision

Find 10–15 prospective buyers, not only end users. Ask how rules are discovered, how updates are announced, who approves an exception, which sources are authoritative, where conflicting copies arise, what current tools cost, what installation/security approval requires, and what budget owner would sponsor a pilot. Collect only authorized examples and baseline timings. Ask for a nonbinding design-partner commitment with two workspaces and one selected repository/channel; avoid promising timelines before source permissions and procurement constraints are known.

Next planning deliverables: detailed connector contracts and integration matrix, enterprise security architecture, AWS bill of materials and sensitivity model, pricing/ROI worksheet, and founder pitch materials. Validate customer ecosystem, target workload and region before treating cost and milestones as fixed. Keep code changes paused until the release plan is agreed.
