# Enterprise Knowledge Engine — market assessment and go-to-market hypotheses

25 November 2026 | v1 desk research. This document distinguishes evidence, assumptions and decisions. It is not primary customer validation, a revenue forecast or a claim that competitors lack any unlisted feature. Companion to ENTERPRISE_FINANCIAL_MODEL.md.

## 1. Decision

Proceed with customer discovery and design-partner acquisition, not an unrestricted enterprise software build. Product architecture should remain horizontal, while the first sales motion targets a narrow operational workflow: rules, exceptions and changes in finance/shared services or outsourced operations. The college is a valuable accessible design partner for multi-department generality, but its budget and usage are unverified. Do not make it the default commercial ICP before testing willingness to pay.

The need for general enterprise search and AI assistants is amply evidenced by existing products; the specific monetizable opportunity for this engine is not yet proven. The differentiation hypothesis is **an authoritative, fact-level, time-aware operating knowledge layer**, not a nicer chatbot, a generic RAG index or an extra rulebook.

## 2. Problem evidence and market scope

- Ardent Partners' 2025 AP survey lists high exception volume as a problem for 53% of respondents; its ePayables benchmark reports 18.4% invoice exception rate and $9.84 average full invoice processing cost. These are survey benchmarks, not the share of exceptions caused by missing knowledge, and not customer-specific savings.
- APQC lists a median five working days to resolve an invoice exception across a sample of 461 companies. This establishes an operational metric, not the causal benefit of our product.
- The Zinnov–Nasscom FY2026 GCC report identifies 2,117 India GCCs across 3,728 units as of March 2026. This is a prospect universe, not a software TAM. GCC industry revenues are not our addressable revenue.
- Enterprise search vendors, governed knowledge management, and policy lifecycle tools already exist. Adoption of these tools indicates category competition and demand; it does not validate that an additional product is necessary.

Primary discovery question: of the time and errors in exception handling, how much is caused specifically by locating, interpreting and resolving current/historical operational rules? If this portion is small or is already addressed by existing systems, the prospect is not qualified.

## 3. Competitive landscape

| Product or substitute | Verified public capabilities | Commercial implication |
|---|---|---|
| Guru | Department-specialized knowledge agents, source integrations, verification states and automated quality, permissions, citations, Slack and MCP interfaces | Closest direct competitor. Cross-source governance and verified answers are not unique. Obtain live demo and quote; test temporal rule scenarios. |
| Glean | Cross-application indexing, access-aware search, knowledge graph, assistant/agent integrations | Strong search incumbent and distribution advantage. Do not compete on connector count or generic knowledge search. |
| Microsoft 365 Copilot / SharePoint agents | Work-grounded chat, connectors, apps and agents; existing Microsoft distribution | Low adoption friction for Microsoft customers; likely default alternative. Explore complementary governed rule API. |
| Amazon Q Business / Quick Suite | Permission-aware answers, enterprise data connections, productivity integrations; Quick Suite positioned as next evolution | AWS hosting is not a moat. Could compete on authoritative rule subsystem rather than generic assistant. |
| Atlassian Rovo | Search, chat, agents; included with eligible Atlassian Cloud plans | Bundled alternative for customers already in Atlassian. |
| ServiceNow Knowledge Management | Article versioning, drafting, publication and retirement controls | Established workflow and governance substitute; potential integration target. |
| PowerDMS and policy lifecycle platforms | Document version control, approval routing, acknowledgments, training/compliance workflows | Strong substitute for formal policy management. Need prove benefit beyond document-level control. |
| Existing SOPs, SharePoint folders, SME chat and email | Familiar tools, no new license, established escalation workflows | Most important practical competitor. Switching costs include cleaning and maintaining knowledge. |
| Custom internal RAG/consultancy | Customer-controlled design, tailor to existing systems | Large GCCs may build rather than buy. Need prove repeatability, lower ownership overhead and measurable outcomes. |

Public product pages show competitive strengths, not comprehensive feature inventories. No claim that any vendor cannot answer historical questions or implement these features. Ask vendors or design partners to run the same benchmark. Guru in particular has a highly overlapping product proposition and is the first comparison to pursue.

### Public price anchors (USD, plan-specific, not India quotes)

Microsoft enterprise Copilot add-on publicly lists $30/user/month with annual billing, requires qualifying plan. Amazon Q Business lists Lite $3 and Pro $20/user/month plus index capacity and other usage; Quick Suite is the newer offering. Atlassian Rovo is bundled in eligible plans. Guru and Glean require current sales quotes for comparable scope. At 50 users and illustrative ₹90/USD, the Copilot add-on is ₹1.35L/month before base licensing; Q Business Pro is ₹90k/month before index and other fees. Our proposed ₹2L/month dedicated pilot subscription is premium to those simplified anchors. These are not feature-equivalent comparisons. India pricing, contractual terms and actual licenses must be validated.

## 4. Defensible product differentiation — hypotheses to test

The engine already has bitemporal facts, source authority, client scoping, deterministic calculation and evidence verification in its evaluated AP prototype. Commercial differentiation requires converting these to a customer-visible outcome and generalizing them safely. Compare:

| Buyer scenario | Our intended product behavior | Test evidence required |
|---|---|---|
| An old FAQ conflicts with an approved policy | Identify current rule and authority; show dated prior rule and cited explanation | Same question on conflicting corpus; score correct rule and rationale |
| Client or department has an exception | Resolve correct rule for explicit scope, with permissions | Owner-approved cross-scope scenarios |
| Audit asks what was true on a past date | Select valid-time interval and source version; separately reconstruct knowledge known at time | Historical corrections, future effective dates and late-recorded change cases |
| Approved policy changes | Trace affected facts, dependent answers and authorized recipients | Change-to-publication time, recall and correction workflow |
| Meeting contains a proposed change | Extract candidate and request owner approval; do not publish automatically | Distinguish discussion vs final decision, reviewer time and accuracy |
| Numeric decision based on policy | Deterministic graph-bound calculation for optional domain capability | Correctness and reproducibility across rule versions |
| No documented rule | Abstain and escalate to assigned owner | Out-of-scope recall/precision and escalation routing |

Run an owner-labeled 30–50 question benchmark per qualified workflow; include adversarially ambiguous business wording, stale source and absent evidence cases without inspecting holdout answers during tuning. Compare standard existing workflow, incumbent available to customer and our engine on same authorized dataset and cost/time. No claims of superiority without results. Record answer accuracy, old-rule errors, citation sufficiency, handling of ambiguous scope, update lag, owner review workload and total time. Our current 98.8% AP benchmark is prototype evidence only, not an independent comparative result.

Potential defensibility: rule identity/version history, source authority and approved organizational policy mappings, tested workflow integrations, accumulated evaluation and correction processes. Architecture alone is replicable. Customer-specific information remains customer-controlled; do not treat it as a freely reusable training asset or lock-in strategy. Sell read-only authoritative knowledge to existing agents via API as complement where they already own employee interface.

## 5. Initial segment evaluation

Scores are analyst hypotheses (1 low, 5 high), equally weighted and not survey results. Access means founder's likely opportunity to reach decision-makers; procurement ease is relative; fit measures prototype relevance. Re-score after interviews.

| Segment | Pain | Budget | Access | Procurement ease | Fit | Total /25 |
|---|---:|---:|---:|---:|---:|---:|
| Mid-market finance/shared services / BPO | 5 | 4 | 3 | 3 | 5 | 20 |
| College / private education | 3 | 2 | 5 | 4 | 4 | 18 |
| Contact center / multi-client operations | 4 | 4 | 3 | 3 | 4 | 18 |
| Manufacturing / quality operations | 4 | 4 | 2 | 3 | 3 | 16 |
| Banking and insurance | 5 | 5 | 1 | 1 | 3 | 15 |
| Broad HR/IT knowledge search | 3 | 3 | 3 | 3 | 2 | 14 |

Recommendation: first buying segment mid-market finance operations and BPO/shared-services teams with multiple client SOPs, frequent revisions, repetitive exception queries and an accountable process owner. Colleges are a parallel discovery channel for access and generic multi-department proof. Avoid regulated bank/insurance deployment until assurance and procurement capacity are mature. Do not rule out higher-margin use cases if actual interviews overturn ranking.

### Ideal customer profile

- India delivery organization or GCC with 100–500+ staff in a target operational workflow or multiple desks sharing knowledge; headcount is a screening hypothesis, not a mandatory cutoff.
- At least two authoritative sources and meaningful policy exceptions/revisions; existing document system plus collaboration platform; named owner who can adjudicate changes.
- Measurable lookup/exception volume, avoidable resolution delay or policy error cost; existing generic assistant is insufficient or customer wants a governed rule layer.
- Economic sponsor (Head of Operations, Finance Shared Services or Global Process Owner); CIO/security and procurement can approve a scoped deployment; customer is willing to provide permitted samples and a comparison baseline.
- Disqualify if static FAQs are sufficient, current tools already meet requirements, no accountable owner, no approved source access, or no plausible budget/value.

## 6. Bottom-up market model

India GCC universe of 2,117 organisations is an external count, not all buyers. Illustrative screen: 10% qualify on workflow and access (about 212 accounts), assumed attainable annual contract ₹24L, implying ₹50.9 crore hypothetical annual serviceable opportunity for this narrowly defined segment. At 5/10/20 customers, illustrative ARR ₹1.2/2.4/4.8 crore at that price. These figures are sensitivity examples, not validated TAM/SAM/SOM. Do not add BPO market revenue or count site units as separate contracts without validation; identify actual qualifying organisations and decision-makers. If qualification rate is 5%, approximately 106 accounts; if 20%, approximately 423. Price and conversion need discovery evidence.

## 7. Commercial concern and offer design

Prior model: dedicated pilot recurring direct cost about ₹89.5k/month and HA ₹2.45L/month under modeled workloads; dedicated pricing starts around ₹2L/month and ₹4.5L/month respectively as unvalidated hypotheses. At these costs, ordinary small education or HR search may not be economically viable. Three options, in order:

1. **Discovery/design partner:** no full live deployment; synthetic or explicitly approved non-sensitive sample, limited trial, clear scope and owner commitment. Cap costs and time. Seek written intent/feedback, not a claimed paid customer.
2. **Paid scoped pilot:** one workflow, one document connector and one assistant, 30–60 days, limited workload. Quote setup and actual deployment/support as a package. Example two-month run at baseline direct cost is ₹1.79L plus one-off onboarding labor ₹60k–1.2L = ₹2.39–2.99L direct; a ₹3–5L pilot quote may be a testable hypothesis if customer sees value. A lower price requires consciously capped subsidy. No committed quote before validated scope. Customer-funded cloud changes cash flow, not total economic cost.
3. **Annual deployment:** dedicated managed or customer-owned AWS with separately priced implementation, usage limits and support; premium for high availability or private deployment. Test economic price floors against budget and actual results. If buyers repeatedly cannot afford them, reconsider infrastructure model (approved secure shared tier), computational budget or segment; never weaken permissions.

Value test: at ₹24L annual subscription, require a credible case for incremental realized value comfortably above cost (target >=2× where achievable). Calculate useful lookups × observed time saved × fully loaded labor × realization, plus measured error/rework/escalations avoided minus owner review and adoption costs. No double counting and no theoretical savings presented as cash. Baseline and agree measurements before pilot.

## 8. Founder-led discovery and GTM sequence

Week 1: build a list of 30–40 target organizations, prioritize existing relationships, alumni, faculty introductions and operations leaders; identify champion, budget owner and technical stakeholder. Use official company sites and opt-in professional networking. Do not scrape private data or send automated mass outreach. Prepare synthetic demo with two policy versions, client override, rule change, missing knowledge and governance steps.

Weeks 2–3: 12–15 interviews (6–8 finance/BPO, 3–4 education, 2–3 adjacent operations). Begin with current workflow, not feature pitch. Obtain explicit permission for notes and examples. Ask:

- Walk me through the last exception where you did not know which SOP applied.
- Where did you look? How long did it take, and who had to become involved?
- What was the last policy change and how did you know people received it?
- How often do sources disagree, and which source wins today?
- What products are already licensed? What do they do well and what fails?
- What outcome would make a new tool worth buying? Who controls budget, security and procurement?
- Which source and one workflow could you authorize for a pilot? What are prohibited sources and model/data requirements?

Record factual examples, rough volumes, measured vs estimated time, current stack, business impact, buyer, budget range, procurement requirements, requested follow-up and evidence confidence. Do not lead with a price or ask only if they like the idea. After workflow discussion, test willingness to allocate time, approved documents or budget, not hypothetical interest alone.

Weeks 3–4: tailor demos for qualified prospects; compare incumbent against owner-labeled examples; propose design-partner LOI or scoped paid pilot conditional on security and scope readiness. Capture buyer feedback about deployment, integration ordering and pricing. No actual customer data until agreed handling controls and legal terms are in place.

Sales stages: identified → contacted → discovery completed → qualified workflow → technical sponsor and budget owner → design-partner intent → security/procurement review → paid pilot → results review → annual contract → department expansion. Stage progression requires evidence, not enthusiasm. Track contact-to-discovery, qualified-to-pilot conversion, time to decision, reasons lost, onboarding hours and acquisition costs.

## 9. Proceed / revise / stop gates

After first 12–15 interviews: proceeding hypothesis requires at least 5 prospects describing material recurring knowledge-related pain with concrete examples, at least 3 with plausible quantified value and identified budget owner, and at least 2 willing to commit a scoped next step (access-approved examples/design-partner meeting or LOI). Target at least one serious paid pilot discussion with budget range before full build. These are proposed thresholds, not statistically representative proof. If unmet, refine the workflow or segment; if incumbents routinely solve it well, stop broad build and revisit differentiated rule API.

Before investor deck: articulate narrow wedge and horizontal expansion, competitive benchmark plan, actual interview evidence (anonymized/permissioned), design-partner intent status, market calculation assumptions, evaluated MVP, security/deployment roadmap, cost sensitivities, milestones and funding ask. Never claim existing revenue, customers, validated comparison or million-dollar opportunity without evidence.

## 10. Sources and limitations

- [Zinnov–Nasscom GCC Landscape FY2026](https://zinnov.com/centers-of-excellence/zinnov-nasscom-india-gcc-landscape-2026-report/); [India Economic Survey 2025–26, chapter 7](https://www.indiabudget.gov.in/economicsurvey/doc/eschapter/echap07.pdf).
- [Ardent Partners AP Metrics 2025](https://corcentric-corpsite.s3.dualstack.us-east-1.amazonaws.com/pdfs/ap-metrics-that-matter-2025.pdf); [State of ePayables 2025](https://www.bottomline.com/download_file/3d6cd137-fa7a-43be-9d71-71e265098e90/6211); [APQC exception resolution benchmark](https://www.apqc.org/what-we-do/benchmarking/open-standards-benchmarking/measures/average-cycle-time-working-days-when).
- Guru [agents](https://help.getguru.com/docs/intro-to-knowledge-agents), [verification](https://help.getguru.com/docs/what-is-verifcation), [pricing](https://www.getguru.com/pricing); Glean [knowledge graph](https://docs.glean.com/security/knowledge-graph), [connectors](https://docs.glean.com/connectors/about), [permissions](https://docs.glean.com/administration/search/faq).
- [Microsoft enterprise Copilot](https://www.microsoft.com/en/copilot/solutions/enterprise), [Amazon Q Business pricing](https://aws.amazon.com/q/business/pricing/), [Atlassian Rovo plans](https://www.atlassian.com/licensing/rovo), [ServiceNow article versioning](https://www.servicenow.com/docs/r/servicenow-platform/knowledge-management/article-versioning.html), [PowerDMS policy management](https://www.powerdms.com/policy-management-software).

Sources are public vendor documentation and secondary/industry research as available at planning date, not hands-on competitor evaluations. Recheck commercial pricing and terms in region; validate actual buyer outcomes directly.
