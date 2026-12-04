# Security pack

What to send a customer's security team, and how the automated checks behind it work. Everything here describes
the code on `main`; planned controls are labelled as planned.

| Document | Purpose |
|---|---|
| [THREAT_MODEL.md](THREAT_MODEL.md) | Data flow, trust boundaries, threats, controls and open items |
| [ACCESS_MATRIX.md](ACCESS_MATRIX.md) | Who sees what on every path; generated from the tests |
| [QUESTIONNAIRE.md](QUESTIONNAIRE.md) | Standard questionnaire answers with status |
| [PENTEST_CHECKLIST.md](PENTEST_CHECKLIST.md) | Scope for an independent penetration test |
| [../operations/DATA_RETENTION.md](../operations/DATA_RETENTION.md) | Erasure, retention and audit export |
| [../legal/DATA_PROCESSING_ADDENDUM.md](../legal/DATA_PROCESSING_ADDENDUM.md) | DPA template (for counsel) |
| SBOM | `sbom` artifact of the latest *Security checks* run on `main` (CycloneDX JSON, backend and web) |

## Automated checks (`.github/workflows/security.yml`)

Run on every pull request, on `main`, weekly on Monday (new advisories for unchanged code) and on demand.

| Check | Tool | Fails when |
|---|---|---|
| Python dependencies | pip-audit 2.10.1, each `backend/requirements-*.txt` with transitive dependencies | Any known vulnerability |
| Web dependencies | `npm audit` | Production: moderate or above. All, including development: high or above |
| Static analysis | Bandit 1.9.4 + `infrastructure/security/bandit_gate.py` | Any finding not in `bandit-accepted.json` |
| Secrets | detect-secrets 1.5.0 + `infrastructure/security/secrets_gate.py` | Any possible secret not in `.secrets.baseline` |
| SBOM | cyclonedx-bom 9.0.2, `npm sbom` | An SBOM is missing or nearly empty |

Dependabot (`.github/dependabot.yml`) opens weekly update PRs for Python and web packages and monthly ones for
GitHub Actions, base images and Terraform providers; they pass the same checks.

### Why custom gates

Bandit's own baseline matches findings by file and message only, so a **new** SQL string built in a file that
already had an accepted one passed silently (checked on 2026-12-03). `bandit_gate.py` pins each accepted finding
to the exact flagged line. `detect-secrets-hook` rewrites its baseline and fails whenever an accepted line moves;
`secrets_gate.py` compares by file, type and secret hash instead.

### Triage rules

- **Dependency advisory:** upgrade. If no fixed version exists, record the advisory, why it does or does not apply,
  and the mitigation in the PR; do not silence the audit.
- **Bandit finding:** fix it. If it is a false positive, add it to `infrastructure/security/bandit-accepted.json`
  with the exact line and a reason a reviewer can check, so the acceptance is visible in the PR diff. (A required
  second reviewer needs branch protection with code owners; not set up while the team is one person.)
- **Possible secret:** if real, revoke it first, then remove it from history. If it is a test value, make it
  obviously fake, then add it to `.secrets.baseline` with `is_secret: false`.

### Reviewed findings (2026-12-03)

- Bandit: 20 findings, all accepted with reasons — 16 SQL strings built from module constants or allow-listed
  fragments with bound values, 3 `urlopen` calls to a fixed localhost URL in the staging smoke client, 1
  deliberate fail-closed `except` in malware screening. Bandit's `assert` check is skipped only for the staging
  smoke client.
- Secrets: 6 audited test values (the CI-only database password in the CI and drill workflows, a fake PAN in the
  redaction test, the Playwright-only NextAuth secret). History: every version of every text file scanned; only those values and
  placeholders found.
- Web: Next.js 14.2.35 had a critical and several high advisories (Server Components denial of service, image
  optimiser remote code execution, request smuggling, server-side request forgery). Next 14 receives no further
  fixes; the web app was upgraded to Next 16.5.0 and React 19. `npm audit`: 0 vulnerabilities.
- Python: 0 vulnerabilities.
