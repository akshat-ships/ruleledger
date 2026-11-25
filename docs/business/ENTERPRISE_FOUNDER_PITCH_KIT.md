# Enterprise Knowledge Engine — founder pitch and fundraising kit

25 November 2026 | v1. Working materials for discovery and early investor discussions, not an offering of securities or a final pitch deck. Company name, founder commitments and IP ownership remain to be established. Use the existing product name as a working title. Refer to ENTERPRISE_MARKET_AND_GTM.md and ENTERPRISE_FINANCIAL_MODEL.md for evidence and assumptions.

## 1. Positioning

One sentence: We help operations teams make decisions using the correct version of their policies and procedures, by turning fragmented documents and approved communications into a continuously governed, time-aware knowledge base.

Category: operational knowledge infrastructure. Initial wedge: policy-driven exception resolution in shared services/BPO/finance operations. Long-term horizontal applicability across departments, not a claim of broad commercial readiness.

Do not lead with RAG or model names. Lead with a concrete question: when a procedure changes, how does every employee know which rule applies to this specific case today — or applied six months ago?

## 2. 30-second pitch

Operational teams rely on SOPs, client memos, spreadsheets and messages that change at different times. When two sources disagree, employees often have to ask an expert before they can proceed. We're building an authoritative knowledge layer that tracks individual rules, their source, scope, effective dates and approval history, and returns verified answers from the right version. We have a working, evaluated prototype for accounts payable. We're now validating the enterprise use case with design partners and preparing secure AWS deployment and live integrations.

## 3. 90-second founder pitch

An enterprise doesn't have one rulebook. It has departments, client-specific exceptions, multiple document versions and decisions made in meetings. A generic search assistant can find relevant information, but a consequential operational decision also needs to know whether that information is still in force, who approved it and which scope it applies to. We are building a governed knowledge engine for that problem.

The existing prototype turns documents into a bitemporal record of facts, resolves authority and applicability, generates cited answers and escalates questions it cannot support. On a controlled 160-question AP evaluation, it achieved 158 correct answers, with 62 of 64 correct on the holdout split. These are prototype results, not enterprise deployment evidence.

Initially, we want to work with finance/shared-services teams where client-specific procedures and exception handling are measurable. Our next product milestone is an enterprise-ready pilot: department-level authorization, AWS and approved Bedrock inference, one live repository integration, a Teams or equivalent assistant, and owner-reviewed changes. We aim to prove improvements in time to resolve policy questions, reduction in avoidable escalations and correctness through a customer-owned evaluation. We are seeking design partners and early investors who can help validate and commercialize this foundation.

## 4. Investor deck narrative (12 slides, draft copy)

| Slide | Main point | Evidence / visual |
|---|---|---|
| 1. Title | Enterprise operational knowledge that stays correct as rules change | Working product name and founder identity; confirm team ownership |
| 2. Problem | Employees must reconcile changing SOPs and exceptions before acting | Actual permitted customer example when obtained; today use clearly labeled synthetic scenario |
| 3. Why now | Enterprise AI adoption and established knowledge tools make retrieval accessible, but governed operational decisions remain a hypothesis | Competitor evidence and AP exception benchmarks; no unsupported AI market valuation |
| 4. Solution | Continuously maintain a record of individual rules and deliver verified answers in existing workflows | Flow: approved sources → candidate → owner approval → temporal record → answers/recall |
| 5. Demonstration | Same question, different dates or clients; new rule cannot publish without proper approval | Current AP demo, label planned live integrations separately |
| 6. Technical validation | 158/160 correct, 62/64 holdout, 159/160 strict citations | Report dated 15 Nov 2026, judge calibration pending, benchmark not customer data |
| 7. Market wedge | Finance operations/shared services, not all enterprise software | GCC count 2,117; hypothetical qualification 10% × ₹24L = ₹50.9cr serviceable scenario |
| 8. Competition | Guru, Copilot, Glean, Q, ServiceNow and policy tools are credible alternatives | Same-workflow comparative test plan; no unsupported feature gaps |
| 9. Business model | Scoped paid pilot, annual contract, implementation and usage bands | ₹3–5L pilot and ₹24L+ annual hypothesis; dedicated cost sensitivity |
| 10. GTM | Founder-led discovery, design partners, pilot and expansion | 12–15 interviews target, 2 serious design partners target; show actual counts only when achieved |
| 11. Roadmap | Secure generic foundation, AWS, live connector, employee interface, customer results | Milestones and gates, not promised dates |
| 12. Ask and team | Capital or introductions to achieve measurable pilot outcomes | Conditional funding scenario, use of funds, founder/team commitments and ownership; do not imply closed funding |

Presentation composition: concise visual deck, one claim per slide, 10–12 minutes including demo. Use source footnotes. No stock enterprise logos implying partnerships or customer status. Keep architecture diagram simple; detailed deployment and security design belong in appendix.

## 5. Prototype demo (5–7 minutes)

Use an isolated synthetic/demo environment; do not expose confidential data or an unapproved shared deployment. Rehearse with a read-only demo and recorded fallback. Use existing AP demo script for exact question wording and expected answers; do not claim planned departmental permissions or live integrations work today.

1. Ask current price-tolerance question and inspect cited rule.
2. Ask same question as of an earlier date; compare dated value and evidence.
3. Ask client-specific exception and show applicability.
4. Demonstrate deterministic calculation using rules from graph.
5. Demonstrate unanswered question and routed expert review.
6. Demonstrate existing history/review/change feed using prepared fixtures without mutating shared demo data.
7. Show target enterprise roadmap: authorized connectors, human review, departmental access and AWS architecture are planned capabilities.

Close with a question relevant to buyer's own workflow. If current demo fails, report it honestly and use recording, not invented output.

## 6. Buyer conversation materials

### First message — finance / operations

Hi [Name], I'm working on an enterprise knowledge engine that helps operations teams resolve questions when SOPs, client instructions and policy versions disagree. We have a working prototype and are validating where this creates meaningful operational value. I'd appreciate 20 minutes to understand how your team handles policy-related exceptions and updates today. This is a discovery conversation, not a sales demo unless you'd like to see it.

### First message — college

Hi [Name], following our conversation about departmental SOPs and rulebooks, I'm exploring a governed knowledge system that keeps track of current and historical rules and helps staff find the correct answer. I'd like to understand the Admissions/Academics workflow and where existing tools fall short. Could we schedule 20 minutes to discuss a concrete example? We can use non-sensitive illustrative material initially.

### Interview script (30 minutes)

0–3 min: context and permission to take notes. Explain we are researching, not collecting confidential records. 3–15 min: ask for the last real policy-related exception, manual steps, authoritative sources, frequency, elapsed time, error impact, update communication and escalation. 15–20 min: current tools and their strengths; whether versions, client scope or approval are actually problematic. 20–25 min: budget owner, required integrations, data restrictions, review responsibility and procurement. 25–30 min: brief synthetic demonstration if wanted, and concrete next step (authorized sample, second meeting or scoped pilot). Record estimates versus measurements separately.

### Qualification rubric (score 0–2 per item)

Recurring pain, measurable impact, temporal/scope complexity, gap in incumbent tools, accountable owner, integration feasibility, security/procurement feasibility, budget sponsor, willingness to provide approved examples, willingness to commit next step. Max 20; preliminary qualify >=14 and no blocking data/ownership constraint. Do not let enthusiasm override evidence. Recalibrate after first interviews.

### Design partner outline (nonbinding discussion draft, not legal agreement)

- Objective: validate one workflow and two knowledge scopes, with named owner and budget sponsor.
- Scope: one source repository, one channel assistant, 20–50 pilot users, authorized corpus and review workflow; no autonomous changes to enterprise systems.
- Success: agreed owner-labeled question accuracy, current/historical rule correctness, query handling time, escalation/review time and adoption; security acceptance separately.
- Responsibilities: partner supplies permitted samples, owner review and baseline metrics; startup supplies configured trial, reporting and support as agreed. No customer data access before approved security and contractual terms.
- Duration: 30–60 day paid pilot after readiness, or short synthetic validation before. Indicative budget only; agree actual pricing and usage caps after discovery.
- Outcome: results review, decision on expansion and annual commercial agreement. No implied purchase obligation from initial expression of interest.

## 7. Funding strategy and capital scenarios

Recommended sequencing: begin introductions now; conduct interviews and obtain design-partner commitments; make a specific fundraise ask once ownership, team and scoped delivery are clear. We are pre-commercial with working MVP, not an idea-only startup or a proven revenue business. Do not represent unregistered entity as incorporated.

Lean three-month founder-led budget: ₹2.9–7.3L (no salaried hires; excludes founder living expenses). Six-month funded budget: ₹24–45.6L with contingency, based on two-engineer plan and limited pilot infrastructure. A possible illustrative raise of ₹40L to fund about six months is not a valuation or committed ask; budget the exact team and cash flow first. Target milestones: two serious design partners, validated buyer problem, generic secure AWS vertical slice, one live integration, independent evaluation, first paid pilot conditional on readiness. Include failure/revision gate. Do not promise milestones without resource and procurement validation.

Illustrative ₹40L use-of-funds (not committed): engineering ₹17L, founder stipend ₹2L, cloud/tools ₹5L, legal/security/contracts ₹5L, pilots and sales ₹4L, reserve ₹7L. This is a scenario aligned to the range, not an entitlement to spend. Do not treat equity dilution, valuation or funding instrument as decided.

### Investor targeting

Prioritize operator angels who understand shared services/BPO, enterprise SaaS pre-seed investors, university/incubator networks and enterprise-focused accelerators. Evaluate actual thesis fit, stage, geography, check size, founder commitment expectations, portfolio conflict, network value and current application status; not just prominent brand names. Seek warm introductions through faculty, alumni and industry operators. An exploratory message:

Hi [Name], I'm building a governed enterprise knowledge engine for operational rules that change across departments and clients. We have an evaluated AP prototype and are now validating the enterprise commercialization path with design partners. I'm looking for feedback from people who understand enterprise SaaS and operations. Would you be open to a short conversation? I can share the prototype and a concise plan for the first pilot.

### Non-dilutive support / programs to investigate

- AWS Activate Founders: AWS advertises a $1,000 starting credit for eligible self-funded startups, with eligibility conditions; credits may offset eligible Bedrock/infra spend. Apply only after checking requirements and do not include credits in base economics until approved.
- YC: students can apply, but accepted founders are expected to commit full-time during and after batch; verify application timing and personal readiness.
- Startup India Seed Fund: published eligibility requires DPIIT recognition and incorporation within its specified age limit. Verify current scheme funding/application availability; not a pre-incorporation funding route. Investigate college incubator and other grant programs independently.

Before equity closing in India, incorporate an appropriate entity, obtain qualified legal/accounting advice, clarify IP and contributor rights and document founders' agreement, cap table, instrument and banking. Exploratory meetings and conditional nonbinding interest can precede incorporation. Do not accept investor money in personal accounts or issue informal equity promises. Review current grant rules and individual program eligibility before applying.

## 8. Investor diligence readiness checklist

| Item | Current status / action |
|---|---|
| Working MVP and benchmark | Existing reports; rerun baseline where appropriate, document limitations and calibration |
| Competitive evidence | Desk research; conduct comparison on same authorized test corpus |
| IP ownership | Unresolved — team, competition and previous repo rights must be clarified |
| Founders and cap table | Unresolved — no assumed commitments or ownership |
| Customer evidence | Initial college conversation only per founder; no confirmed paid customer |
| Security and architecture | Planning specs, not implemented enterprise controls |
| Financial model | Editable assumptions; official regional quotes and token measurement pending |
| Contracts and company | Legal counsel and incorporation needed before relevant binding transactions |
| Roadmap | Scoped milestones and acceptance gates documented |

Data room structure: pitch, product/architecture, sanitized evaluation summaries, validation notes and consent, financial model, business and delivery plan, IP/legal and team documentation when available. Do not put customer confidential files, credentials, employee data or private source code in a broadly shared folder. Share selectively according to rights and access.

## 9. Evidence and references

- Existing evaluation: `reports/eval_20261115_all.md`, `README.md`, `PROGRESS.md`; current market and pricing evidence in ENTERPRISE_MARKET_AND_GTM.md. A reported score is not a customer SLA or independently reproduced benchmark.
- [AWS Activate credits](https://aws.amazon.com/startups/credits), [YC FAQ](https://www.ycombinator.com/faq), [Startup India Seed Fund FAQ](https://seedfund.startupindia.gov.in/faq), [DPIIT recognition](https://www.startupindia.gov.in/content/sih/en/startupgov/startup_recognition_page.html). Program terms and availability change; legal conclusions require qualified counsel.

## 10. Next action

Start with the college conversation and 5 warm finance/operations introductions; target 12–15 interviews over 2–4 weeks. Maintain factual discovery records. Return to planning and select first source integration/customer scope after findings. Pitch material should be updated with actual outcomes before a formal fundraise. Application development remains paused until implementation decision and budget are agreed.
