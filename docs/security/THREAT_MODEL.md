# Threat model

Scope: the Ruleledger API, workers, web app, Teams bot, agent (MCP) API, SCIM endpoint, PostgreSQL and the evidence
bucket, as built on this branch. Method: data-flow diagram, trust boundaries, STRIDE per boundary, each threat
mapped to the control and to the test or document that shows it. Reviewed by the engineering team only; an
independent review has **not** been done (see PENTEST_CHECKLIST.md). Last reviewed 2026-12-03.

## Assets

| Asset | Why it matters |
|---|---|
| Approved rules and their evidence | Wrong or leaked rules cause wrong payments and disclose internal policy |
| Source documents and messages | May contain personal data, vendor bank details, contract terms |
| Questions, answers, feedback | Reveal what people are working on; personal data |
| Identity data (SCIM users, groups, bindings) | Controls who can see what |
| Governance decisions and audit logs | Evidence for auditors; must not be altered |
| Credentials: database roles, SCIM bearer, bot app secret, AWS roles | Each one opens a path above |

## Data flow and trust boundaries

```mermaid
flowchart LR
  subgraph Internet
    B[Browser]
    T[Microsoft Teams / Bot Connector]
    E[Entra ID: sign-in + SCIM]
    AG[AI agent client]
  end
  subgraph App["Ruleledger (customer AWS account)"]
    W[Web app: Next.js server, session cookie]
    API[API]
    WK[Workers: parse, scan, extract, answer, deliver]
    DB[(PostgreSQL with row security)]
    S3[(Evidence bucket)]
  end
  M[Model provider via redacting gateway]
  B -- TB1 HTTPS + Entra session --> W
  W -- TB2 bearer token, server side --> API
  T -- TB3 signed Bot Framework JWT --> API
  E -- TB4 SCIM bearer --> API
  AG -- TB5 Entra token, MCP --> API
  API -- TB6 role per path --> DB
  WK --> DB
  WK --> S3
  WK -- TB7 redacted text --> M
  U[Uploaded files and connector content] -- TB8 untrusted content --> WK
```

TB = trust boundary. Content entering at TB8 is attacker-controllable even when the uploader is trusted (a forwarded
e-mail, a vendor PDF).

## Threats and controls

Status: **Tested** = control exists and an automated test fails if it breaks. **Built** = control exists, no
dedicated automated test. **Open** = not done; tracked below.

### Spoofing

| # | Threat | Control | Status | Evidence |
|---|---|---|---|---|
| S1 | Forged user token at the API | Entra v2 tokens verified: issuer per tenant, audience, scope, signature from tenant keys, expiry; identity is `oid`, never a name claim | Tested | `tests/test_entra_auth.py`, ADR-078 |
| S2 | Forged Teams activity | Bot Connector JWT: issuer, audience, endorsements, `serviceUrl` claim match, key refresh; one tenant only | Tested | `tests/test_teams.py`, ADR-077 |
| S3 | Forged SCIM call | Separate bearer secret, constant-time compare, dedicated least-privilege database role | Tested | `tests/test_provisioning.py`, ACCESS_MATRIX.md |
| S4 | Agent calls with someone else's identity | MCP uses the caller's own Entra token; origin allow-list; protected-resource metadata | Tested | `tests/test_agent_mcp.py` |
| S5 | Unlinked or deactivated identity still acting | Every path requires an active identity binding, principal and membership | Tested | `tests/test_access_matrix.py` (unlinked, deactivated personas) |

### Tampering

| # | Threat | Control | Status | Evidence |
|---|---|---|---|---|
| T1 | Changing a rule without approval | Publication requires a reviewer decision bound to the reviewed digest; high-risk topics need a second person; authority ranks block lower-ranked sources | Tested | `tests/test_publication_db.py`, ADR-063 |
| T2 | Editing audit history | Audit tables have only read and insert row policies, so application roles cannot change or delete entries; only the migration owner can (person erasure removes names and e-mail from identity audit details, and records that it did); export is hash-chained and verifiable | Tested | `tests/test_erasure.py` (tamper detection), staging role check |
| T3 | Cross-tenant write | Row security on organization and request identity; every table carries the organization | Tested | ACCESS_MATRIX.md (other-organization persona) |
| T4 | Malicious upload altering the knowledge base | Quarantine, malware scan, human review and explicit release before parsing; extraction only proposes candidates | Tested | quarantine and release tests |
| T5 | Dependency or build tampering | Pinned versions, lockfile, `npm ci`, dependency audit and SBOM per change | Built | `.github/workflows/security.yml` — actions pinned by tag, not SHA (Open O3) |

### Repudiation

| # | Threat | Control | Status | Evidence |
|---|---|---|---|---|
| R1 | Owner denies approving a change | Governance audit with actor, time, digest; two-person erasure with tombstone | Tested | governance and erasure tests |
| R2 | Disputed identity changes | Identity audit for every SCIM and admin change | Tested | `tests/test_provisioning.py` |

### Information disclosure

| # | Threat | Control | Status | Evidence |
|---|---|---|---|---|
| I1 | Employee reads a rule whose evidence they may not see | Access requires every evidence revision of a rule version to be readable; enforced in SQL on lookup, lexical, vector and hybrid search | Tested | ACCESS_MATRIX.md (21 paths × 9 personas) |
| I2 | Access outlives revocation (stored answers, queued Teams replies, notifications) | Re-checked on read and before sending; five ways access ends tested on ten paths | Tested | ACCESS_MATRIX.md "when access ends" |
| I3 | Rule text leaked through notifications | Messages carry only the topic and a link, never the rule text | Tested | delivery tests |
| I4 | Personal data sent to the model provider | One gateway; PAN, bank accounts, IFSC and phone numbers redacted; calls logged redacted | Tested | `tests/test_redaction.py` |
| I5 | Token theft from the browser | Access tokens stay in the encrypted server-side session; browser talks only to its own origin; CSP, `frame-ancestors 'none'`, no-referrer | Tested | Playwright `security headers` test |
| I6 | Erased content still retrievable | Purge removes content from every table it flows to; canary scan of every column | Tested | `tests/test_erasure.py`, ADR-080; backups and WAL until expiry (Open O6) |
| I7 | Secrets committed to the repository | Secret scan on every change against an audited baseline; history scanned once | Tested | `infrastructure/security/secrets_gate.py` |
| I8 | Data in transit or at rest | TLS to the load balancer and database (`verify-full`); RDS encrypted; S3 server-side encryption, TLS-only bucket policy | Built | `infrastructure/aws-staging` (runtime not deployed; S3 uses SSE-S3, not a customer key — Open O5) |

### Denial of service

| # | Threat | Control | Status | Evidence |
|---|---|---|---|---|
| D1 | Flooding questions or model spend | Outstanding-question limit per person (429); bounded job queue; agent API per-person rate limit | Tested | API and MCP tests |
| D2 | Huge or decompression-bomb uploads | Body and part limits; size limit before scanning; Office files rejected above 1,000 archive entries or an expanded-size cap; block and payload caps in parsing | Tested | upload and parser tests |
| D3 | Web framework vulnerabilities | Next.js 16.5 (no known advisories at upgrade); weekly `npm audit` | Tested | security workflow |
| D4 | Volumetric attack | Not handled by the app; WAF and rate limits at the edge | Open | O1 |

### Elevation of privilege

| # | Threat | Control | Status | Evidence |
|---|---|---|---|---|
| E1 | Employee performs owner actions | Role from active membership, checked in SQL; owner-only paths in the matrix | Tested | ACCESS_MATRIX.md |
| E2 | Compromised worker writes rules or reads everything | Separate database roles per job with only the grants needed; start-up role checks | Tested | staging role check, `check_*_role` |
| E3 | Prompt injection in a document steers the model | Models only propose; answers are composed from approved rule text selected by ID and verified against citations; extracted rules need human approval; prompts mark content as untrusted | Tested | `tests/test_evaluation.py`: injection questions and seven hostile-model scenarios over every answerable case; one known gap (Open O7) |
| E4 | SCIM token used to grant owner | Group-to-role mapping is set by an administrator, not by SCIM; SCIM role cannot change mappings | Tested | `tests/test_provisioning.py`, staging check |
| E5 | Admin CLI misuse | Runs only with the migration-owner database URL; destructive commands need `--yes` and two owners | Built | ADR-080 |

## Open items

| # | Item | Plan |
|---|---|---|
| O1 | No WAF or edge rate limiting deployed | Part of the AWS runtime work (excluded so far) |
| O2 | No external penetration test | Run PENTEST_CHECKLIST.md with an independent tester before the first customer pilot with real data |
| O3 | GitHub Actions pinned by tag; container base image by tag, not digest | Pin by SHA/digest; Dependabot keeps them current |
| O4 | No container OS-package scan | Add an image scanner to the release pipeline once the image build runs in CI against a registry |
| O5 | S3 uses SSE-S3; no customer-managed KMS key | Decide per customer; switch to SSE-KMS where required |
| O6 | Erased content persists in backups and WAL until expiry | Documented in DATA_RETENTION.md; contract states the backup horizon |
| O7 | If generator and verifier are both compromised, unsourced text without numbers passes (measured every run, ADR-082); no live-model red team yet | Stricter span check or a verifier from a different provider; live red-team run once staging exists |
| O8 | Principal ids derived from user names survive erasure | Opaque ids (ADR-080) |
| O9 | Logs, metrics and alarm definitions exist (ADR-084) but no alarms are deployed; no single command to disable a person immediately | Deploy alarms with the AWS runtime; add an immediate disable command |
