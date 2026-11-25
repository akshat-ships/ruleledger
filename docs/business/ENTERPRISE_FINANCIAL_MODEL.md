# Enterprise Knowledge Engine — financial model and unit economics

Planning model v1 | 25 November 2026. Companion to ENTERPRISE_SECURITY_AND_AWS.md. All monetary outputs are illustrative assumptions, not quotations, customer commitments or validated forecasts. Executable, editable calculation: `docs/business_case_model/enterprise_cost_v2.py` (standard Python, no cloud access).

## 1. Financial conclusion

Dedicated infrastructure is a reasonable enterprise starting point, but it creates a minimum viable contract size. Small departments may not justify a dedicated production environment. Validate willingness to pay before committing to the full deployment design; use a time-limited controlled pilot, customer-funded cloud, or a future approved shared-infrastructure tier when economics require it. Do not cut access controls or privacy to reduce costs.

## 2. Assumptions and workload

USD for infrastructure; illustrative FX ₹90/USD; 730 hours/month; Linux x86 Fargate planning rates $0.045/vCPU-hour and $0.005/GiB-hour; 20% cloud contingency; blended model input $1/M and output $4/M tokens; delivery support ₹1,500/hour fully loaded planning rate. Rates are intentionally rounded planning inputs, not verified Mumbai quotes. Mumbai is a candidate region; confirm actual service and model availability, quotas, tax and regional rates before purchase. Public AWS pricing pages validate billing dimensions; third-party regional listings vary, so use an official regional AWS calculator quote before contracting.

| Scenario | Invited users | Questions/month | Changed docs/month | Communication events/month |
|---|---:|---:|---:|---:|
| Founder staging | 0 customer users | 1,000 test | 100 | 1,000 |
| Dedicated pilot | 50 | 10,000 | 100 | 10,000 |
| HA enterprise | 250 | 50,000 | 500 | 50,000 |

Pilot and HA workload assume half of invited staff active, 20 asks/workday over 20 days. This is deliberately high usage for stress budgeting, not an adoption forecast. Record observed usage in pilot and revise. Staging is scheduled/ephemeral, not an always-on customer environment. HA profile doubles ECS allocations and budgets larger multi-AZ DB/network capacity, subject to actual sizing and load tests.

## 3. Monthly infrastructure budget (USD)

| Item | Staging | Dedicated pilot | HA enterprise |
|---|---:|---:|---:|
| ECS application and worker compute | 22 | 281 | 562 |
| RDS and database backups | 35 | 100 | 300 |
| S3 and evidence storage | 5 | 15 | 45 |
| Network, ALB, WAF, endpoints and traffic | 25 | 100 | 240 |
| Telemetry, registry, secrets, keys and misc. | 15 | 35 | 100 |
| Answer inference | 12 | 120 | 600 |
| Changed document inference | 1.80 | 1.80 | 9 |
| Communication triage inference | 0.70 | 7 | 35 |
| OCR, audio and retry allowance | 10 | 30 | 100 |
| Subtotal | 126.50 | 689.85 | 1,991.10 |
| With 20% contingency | 151.80 | 827.82 | 2,389.32 |
| INR/month | 13,662 | 74,504 | 215,039 |

Compute follows architecture BOM: pilot 7 vCPU/14 GiB continuously, HA 14 vCPU/28 GiB continuously. Staging 400 vCPU-hours/800 GiB-hours. Non-compute service lines are allowances to replace with itemized regional quotes: instance class and storage, snapshot volumes, NAT hours/GB and IP costs, ALB hours/LCU, WAF requests, endpoints per AZ, storage requests and retention, logs/metrics, ECR and secrets/KMS. Taxes, external platform licenses, self-hosted GPUs, staffing, assurance and implementation are not included in infrastructure total. Budget alerts do not necessarily prevent spending; implement workload quotas and admission controls.

### Inference and capture

Per answer across all calls: 8k input and 1k output tokens = $0.012. Per changed or initial document: 10k input and 2k output = $0.018. Per communication event screened: 500 input and 50 output = $0.0007. Initial 500 documents cost $9 text inference alone; actual onboarding includes document complexity, parsing, OCR, retries, permission reconciliation and human review. Do not extrapolate demo evaluation costs to Bedrock. Measure uncached token distributions by model, task, modality, failure/retry and context size. Long meeting transcripts need their own token/minute budget; OCR and audio allowance is a placeholder pending representative samples. Use approved cheaper routing/classification models and deterministic rules where accuracy permits. No assumed cache or batch discounts.

## 4. Delivery economics and pricing hypotheses

Direct recurring delivery cost (COGS proxy) = cloud including reserve × FX + allocated support time. Pilot assumes 10 support hours/month/customer, HA 20. This excludes acquisition, R&D, finance/legal, general administration and one-off onboarding; allocate these separately. Customer reviewer time is their own cost, not our support cost. Support assumptions must be measured even where customer pays AWS directly.

| Metric | Dedicated pilot | HA enterprise |
|---|---:|---:|
| Direct support/month | ₹15,000 | ₹30,000 |
| Total recurring direct cost/month | ₹89,504 | ₹2,45,039 |
| Illustrative subscription/month | ₹2,00,000 | ₹4,50,000 |
| Implied annual subscription | ₹24 lakh | ₹54 lakh |
| Direct contribution margin | 55.2% | 45.5% |
| Subscription for 60% direct margin | ₹2.24 lakh/month | ₹6.13 lakh/month |
| Direct cost at 3x AI unit prices | ₹1.17 lakh/month | ₹3.84 lakh/month |
| Margin at 3x AI unit prices | 41.3% | 14.6% |

These prices are economic hypotheses, not validated market rates. A 60% direct margin is a planning goal, not a forecast. At triple model cost, 60% margin requires about ₹2.93 lakh/month pilot and ₹9.60 lakh/month HA. This is why a flat unlimited-seat offer is risky. Offer limited included queries, document processing, communication events and transcript minutes, plus metered overages or customer-approved budget caps. Price by workspace/value and workload bands rather than only seats. Consider an implementation fee separately: example 40–80 engineering hours × ₹1,500/hour = ₹60k–₹1.2L direct labor before integration discovery and security review, with quote and scope agreed. A time-limited pilot can be discounted deliberately as customer acquisition, not represented as profitable recurring business. No unlimited custom integrations.

## 5. Commercial scale — dedicated HA scenario

Assuming every customer has the same HA workload and ₹4.5L/month subscription, and direct costs/support scale linearly. No economies of scale or churn assumptions. This is a scenario, not a revenue forecast or TAM.

| Customers | ARR | Annual direct delivery cost | Annual contribution before shared overhead |
|---:|---:|---:|---:|
| 5 | ₹2.70 crore | ₹1.47 crore | ₹1.23 crore |
| 20 | ₹10.80 crore | ₹5.88 crore | ₹4.92 crore |
| 50 | ₹27.00 crore | ₹14.70 crore | ₹12.30 crore |

At 50 customers, assumed 1,000 support hours/month (~6.25 full-time 160-hour equivalents before utilization/coverage). Dedicated infrastructure does not magically become inexpensive at scale; automate deployments, incident monitoring, connector updates and support. Assess hybrid isolation only after enterprise authorization, cost and tested tenancy controls. Add actual shared operating expenses, CAC, collection delays, churn, onboarding revenue/cost and taxes before calculating profitability or cash requirements.

## 6. Capital planning and launch options

Founder-led approach (3 months to design partner and technical proof): no full-time hires assumption; staging ₹0.4–0.6L, specialist contracting ₹1–3L, legal/IP/entity ₹0.5–1.5L, discovery/travel/tools ₹0.5–1L, reserve 20%. Total about ₹2.9–7.3L, excluding founder living expenses and paid customer production cloud. Founder time is not free economically even if unpaid. Milestone: buyer evidence and a reproducible secure synthetic vertical slice, not broad production readiness.

Funded six-month approach: two engineers ₹12–18L; founder stipend ₹0–3L; infrastructure/tools ₹3–6L; legal/security/contracting ₹3–7L; pilot/sales/travel ₹2–4L. Total ₹20–38L before reserve, ₹24–45.6L with 20% reserve. Cloud budget assumes limited staging/one active pilot, not multiple HA deployments. No validated salary quotes or grant proceeds. If multiple pilots require extra cost, add their monthly COGS and expected payment timing explicitly. Target fundraising amount only after founder/team commitment, IP rights, buyer evidence and delivery scope are confirmed.

## 7. Buyer ROI and qualification

Example: 50 employees × 10 useful lookups/day × 20 days × 3 minutes saved = 500 hours/month. At ₹500/hour fully-loaded labor, theoretical time value is ₹2.5L/month. At 50% realized impact it is ₹1.25L/month, below the illustrative ₹2L subscription. Do not assume time saved equals layoffs or cash savings. Quantify error reduction and escalations without double counting; include customer owner review and implementation time. This example shows why the first buyer should have measurable high-volume workflows or expensive policy mistakes. A low-volume college department may be a valuable design partner but not a commercially profitable standalone deployment.

Discovery should obtain real lookup volumes, time, error costs, existing license spend, review workload, purchasing budget and deployment constraints. Start with a specific workflow and translate gains to conservative value. Price and product tier must follow willingness to pay and delivery economics, not the size of the theoretical problem alone.

## 8. Next checklist

1. Obtain official AWS regional calculator estimate using exact Fargate task hours, RDS configuration, networking, storage and logging.
2. Benchmark approved Bedrock models on uncached workloads using synthetic data after budget approval; record token distributions, accuracy, structured-output success and timing.
3. Measure connector event volume, retention and OCR/audio usage; calculate initial backfill and ongoing charges separately.
4. Interview 10–15 buyers and secure design-partner intent; validate support and willingness-to-pay assumptions.
5. Maintain a monthly cash-flow and runway model when team/contract assumptions become known; do not treat ARR as cash collected.

## Pricing references

- [AWS Fargate pricing](https://aws.amazon.com/fargate/pricing/), [RDS PostgreSQL pricing](https://aws.amazon.com/rds/postgresql/pricing/), [S3 pricing](https://aws.amazon.com/s3/pricing/), [VPC pricing](https://aws.amazon.com/vpc/pricing/), [PrivateLink pricing](https://aws.amazon.com/privatelink/pricing/), [ALB pricing](https://aws.amazon.com/elasticloadbalancing/pricing/), [Bedrock pricing](https://aws.amazon.com/bedrock/pricing/), [AWS Pricing Calculator](https://calculator.aws/).
- Regional Fargate cross-check (third party; inconsistent listings reinforce need for official quote): [Usage AI](https://instances.usage.ai/fargate?region=ap-south-1), [CloudCostDB](https://cloudcostdb.com/aws/containers/fargate/).
