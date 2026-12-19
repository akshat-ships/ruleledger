# Security questionnaire — standard answers

Answers to the questions most enterprise security reviews ask (SIG Lite / CAIQ style), for copying into a
customer's form. Each answer says what is **true today** and links the evidence. Do not edit an answer to say more
than its evidence shows; update the evidence first.

Status: **Yes** — in place and tested. **Partly** — in place with a stated gap. **Planned** — designed, not built or
not deployed. **No** — not in place. Last reviewed 2026-12-03.

## Company and compliance

| Question | Answer | Status |
|---|---|---|
| Do you hold SOC 2, ISO 27001 or similar certification? | No. Ruleledger is pre-commercial. We provide the evidence in this pack instead and support customer audits (DPA §5). | No |
| Has an independent penetration test been performed? | Not yet. The scope is ready (PENTEST_CHECKLIST.md) and it will be done before the first pilot with real data. | Planned |
| Do you have written security policies, staff training and background checks? | Not as a formal programme; the team is small. Engineering rules are in AGENTS.md, CONTRIBUTING.md and SECURITY.md. | No |
| Do you have cyber insurance? | No. | No |
| Do you sign a data processing agreement? | Yes, from the template in `docs/legal/DATA_PROCESSING_ADDENDUM.md`, after counsel review. | Partly |
| Which laws have you designed for? | India's DPDP Act 2023 and Rules 2025 (erasure, retention, processor role, log retention). Legal conformity is for counsel to confirm. | Partly |

## Hosting and data location

| Question | Answer | Status |
|---|---|---|
| Where is customer data hosted? | In a dedicated AWS environment per customer, in a region the customer approves (Mumbai for India). | Planned (staging infrastructure as code exists; runtime not deployed) |
| Is the environment shared with other customers? | No: one environment per customer. Within it, every row carries the organization and row-level security fences organizations and people. | Yes (application), Planned (infrastructure) |
| Which sub-processors do you use? | AWS (hosting), Microsoft and Anthropic for AI processing through Microsoft Foundry (redacted text only), an e-mail provider if e-mail notifications are on. See DPA Schedule C. | Yes |
| Where is AI processing done? | In the United States: Claude and the embedding model run on Microsoft Foundry Data Zone Standard (US) deployments, checked against Azure before a deployment is configured (ADR-127). Stored data stays in the deployment's AWS region. | Built; not yet run against a live Foundry resource |
| Is customer data used to train models? | No. Text is sent only for the customer's own processing, redacted; provider-side retention follows the provider agreement. | Yes |

## Identity and access

| Question | Answer | Status |
|---|---|---|
| Do you support SSO? | Yes, Microsoft Entra ID (OpenID Connect, PKCE). Other identity providers are not supported yet. | Yes |
| Do you support automated provisioning and deprovisioning? | Yes, SCIM 2.0 from Entra; deprovisioned people lose access on every path. | Yes |
| How quickly can you revoke one person's access? | Immediately, with one administrator command that turns off the person, all identity links and memberships; an Entra sync cannot re-enable them until the suspension is lifted. Tested on every access path. | Yes |
| Is MFA enforced? | Through the customer's Entra Conditional Access; Ruleledger has no passwords of its own. | Yes (customer-controlled) |
| How is access to content controlled? | Per source, per person, with expiry. A rule is visible only if the person may read all of its evidence. Enforced in the database, checked again before delivery. | Yes — ACCESS_MATRIX.md |
| How do you prove access control works? | A permission regression suite checks 9 personas × 21 paths and five ways access ends on every change; the matrix document is generated from it. | Yes |
| Are roles least-privilege? | Separate database roles for reading, answering, governance, workers, release, screening and SCIM, each verified at start-up. | Yes |
| Who at the vendor can access customer data? | Only staff with access to the customer's AWS account, time-bound and logged. Procedure for support access is designed, not operated yet. | Planned |

## Data protection

| Question | Answer | Status |
|---|---|---|
| Is data encrypted in transit? | Yes: HTTPS to the load balancer, TLS with certificate verification to the database. | Partly (configured in infrastructure code; runtime not deployed) |
| Is data encrypted at rest? | Yes: RDS storage encryption and S3 server-side encryption (AWS-managed keys). Customer-managed KMS keys are not yet offered. | Partly |
| Is personal data minimised before AI processing? | Yes: PAN, bank account numbers, IFSC codes and phone numbers are redacted in one gateway before any model call. | Yes |
| Can you delete a customer's or a person's data? | Yes: source erasure and person erasure (two-owner approval), verified by a test that scans every column; object versions deleted; backups expire on their cycle. | Yes — ADR-080 |
| How long do you keep data? | Customer-set windows for answers, notifications and rejected uploads; rules kept until erased; audit logs at least one year. | Yes — DATA_RETENTION.md |
| Are backups taken and tested? | Automated database backups (7 days in staging plan). A backup-and-restore drill runs weekly in CI against a local stack: row security, grants, answers and the audit chain are checked and the restored copy serves answers. An RDS restore has not been drilled. | Partly |

## Application security

| Question | Answer | Status |
|---|---|---|
| Do you have a secure development process? | Pull requests with CI on every change: unit, database and permission tests, API contract, end-to-end UI tests, plus security checks below. | Yes |
| Do you scan dependencies for vulnerabilities? | Yes, Python (pip-audit) and web (npm audit) on every change and weekly; Dependabot opens update PRs. | Yes |
| Do you run static analysis? | Yes, Bandit on the backend; every accepted finding is reviewed and pinned to its line with a reason. | Yes |
| Do you scan for committed secrets? | Yes, on every change against an audited baseline; full history scanned once (2026-12-03, clean). | Yes |
| Do you produce an SBOM? | Yes, CycloneDX for backend and web on every change, kept as build artifacts. | Yes |
| Do you scan container images? | Not yet for OS packages; Python packages in the image are covered by the dependency scan. | Planned |
| How do you handle untrusted uploads? | Quarantine, malware scan, human review and explicit release before parsing; archive and size limits. | Yes |
| How do you handle prompt injection? | Models only propose; answers use approved rule text chosen by ID and verified against citations; extracted rules need human approval. Every change runs injection questions and simulated compromised models; one documented gap remains when both generator and verifier are compromised (ADR-082). Not yet tested with live models. | Partly |
| Are security headers set? | Yes: strict CSP, frame-ancestors none, nosniff, no-referrer, HSTS in production. | Yes |
| Is there a WAF? | Designed into the AWS topology, not deployed. | Planned |

## Logging and incident response

| Question | Answer | Status |
|---|---|---|
| Are administrative and governance actions logged? | Yes: governance and identity audit logs; application roles cannot change them. | Yes |
| Can we export audit logs? | Yes, as hash-chained JSON Lines with a manifest; tampering is detectable. | Yes |
| Do logs contain customer content? | No raw documents, prompts or tokens in application logs; model calls logged redacted. | Yes |
| Do you monitor and alert on security events? | Structured, content-free logs (every request with a request id, every worker failure by error class) and queue, failure and spend metrics are built and tested; the alarm set and runbooks are written (MONITORING.md, RUNBOOKS.md). Alarms are not deployed yet (AWS runtime). | Partly |
| Do you have an incident response plan? | Runbooks cover containment, evidence and customer notice (RUNBOOKS.md R10), with the DPA's 48-hour commitment. Not yet rehearsed. | Partly |
| How are vulnerabilities reported? | Privately to the repository owner (SECURITY.md). No bug bounty. | Partly |

## Business continuity

| Question | Answer | Status |
|---|---|---|
| What are your RPO and RTO? | Proposed for a pilot: RPO ≤ 24 h, RTO ≤ 8 h. The restore procedure is drilled locally (docs/operations/DRILLS.md); not yet in AWS. | Planned |
| Is the service highly available? | Not in the pilot configuration (single instance, single-AZ database by default). Multi-AZ is the production design. | Planned |
