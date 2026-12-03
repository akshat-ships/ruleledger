# ADR-081 — Security pack and automated security checks

Fourth part of M8. Goal: what a customer's security team asks for, backed by checks that run on every change.

**Decision.**

- A separate *Security checks* workflow: pip-audit on every requirements file, `npm audit` (production at
  moderate, everything at high), Bandit, detect-secrets, and CycloneDX SBOMs for backend and web kept as artifacts.
  It runs on pull requests, on `main`, weekly and on demand. Dependabot opens update PRs.
- Two small gates replace the tools' own baselines. Bandit's baseline matches by file and message only, so a new
  SQL injection in a file with an accepted finding passed (reproduced). `bandit_gate.py` pins each accepted finding
  to its flagged line with a reason. `detect-secrets-hook` fails whenever an accepted line moves; `secrets_gate.py`
  compares by file, type and secret hash. Both were tested against an injected finding, a moved line, and an
  unrelated edit.
- Documents: threat model (STRIDE per trust boundary, each control marked Tested / Built / Open with evidence),
  questionnaire answers with the same discipline, penetration test scope, pack index. SECURITY.md points to them.

**Web upgrade (forced by the scan).** `npm audit` found a critical and several high advisories in Next.js 14.2.35
that apply to this app (App Router and Server Components denial of service among them). The 14.x line gets no more
fixes, so the web app moved to Next.js 16.5.0 and React 19:

- route `params` are now a Promise;
- `middleware.ts` became `proxy.ts`;
- ESLint 9 flat config replaces `next lint`;
- three effects no longer set state synchronously (React Compiler lint rule).

The upgrade also surfaced latent issues:

- `useEffect(() => el.scrollIntoView())` returned a Promise in current Chrome, which React treats as an invalid
  cleanup;
- two end-to-end helpers read the latest call to a path, which the list refresh (GET) after a write could
  overtake, so assertions occasionally checked the wrong request;
- the mock API reused one upload id.

Two dev-only settings changed: the dev-tools badge is off because it covered the sidebar's account button, and
`agentRules` / `experimental.agentUpgrade` are off so `next dev` does not write a `web/AGENTS.md` alongside the
repository's own.

**Consequences and limits.**
- The checks prove absence of *known* issues in what they scan; they are not a penetration test, which has not
  been done.
- No container OS-package scan, no DAST, actions and base images pinned by tag rather than digest; listed as open
  items in the threat model.
- Running the downloadable Gitleaks binary was not possible in the development environment, so the secret scan uses
  detect-secrets, which looks at the current tree only; history was scanned once by extracting every blob.
- Approving an accepted finding is visible in the PR diff but not enforced by a second reviewer.
