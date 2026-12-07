# Ruleledger

Working name. Ruleledger keeps a team's operating rules current and answerable. It reads the places where rules
change (Teams and Slack channels, shared mailboxes, SOPs, spreadsheets, scans), proposes the change, routes it
through the team's own approval chain (including the client), publishes it with exact citations and tells the people
it affects. Anyone can then ask what the rule is, today or as of any date, and get an answer quoted from the source.

The first problem it is built for: in outsourced accounts payable, getting a client's rule change from "agreed in a
chat" to "every processor applies it" takes about two weeks. The target is one day.

## Status

Pre-pilot. The full loop below is built and tested against synthetic data, fake Microsoft/Slack APIs and scripted
models. It has **not** yet run with a customer, a real Microsoft or Slack tenant, or a live model in a deployed
environment, and no deployment runtime wires the connectors yet. No customer data or production credentials belong
in this repository. Progress, open issues and first-run evaluation numbers are in
[docs/engineering/PROGRESS.md](docs/engineering/PROGRESS.md); every design decision has an ADR in
[docs/architecture/](docs/architecture/).

## What it does

| Step | What exists |
|---|---|
| **Capture** | Connectors for Teams channels (by channel membership), Slack channels, shared mailboxes and SharePoint libraries (for a whole team through an Entra group, or up to five consenting people), OneDrive and meeting transcripts; Google shared drives and Gmail labels; document upload through a reviewed quarantine (Word, Excel, PowerPoint, PDF including scans and page photos via local OCR, email, chat exports, transcripts). Forwarding addresses capture rule-change email from any mail system (authenticated senders from allowed domains only). Owners connect, pause and disconnect sources from the app. |
| **Understand** | Messages are triaged; rule changes are extracted with their effective date ("from Monday", "ab se", "new FY"), grouped into one change case per setting, and checked for text that tries to instruct the AI. |
| **Decide** | An owner confirms each proposal; an independent reviewer and the configured approval chain (parallel steps, k-of-n, deadlines, delegation, client approvers by single-use link) approve it. Source authority decides between conflicting sources, not recency. |
| **Publish** | Bitemporal rules: every version records when it is true and when it was known, links to its exact passage, and is replaced or retired, never deleted. |
| **Tell people** | Change feed, email and Teams notifications, acknowledgement tracking, recall of answers that relied on the old rule. |
| **Answer** | Questions in the web app, Teams or an API get answers only from published rules the asker may see, with citations; "as of" any date; otherwise a not-covered card routed to a named expert. |
| **Keep it healthy** | A background scan flags rules whose sources were replaced and rules that disagree; owners retire or confirm them (Review → Rule health). Lead time per change is measured step by step (Insights). |
| **Administer** | Organization administrators (granted by the operator) suspend and restore people, link Teams and Slack accounts, map Microsoft groups to roles, set retention and watch service health in the app. Purge and erasure stay with the operator. |

Security model: PostgreSQL row-level security fences every tenant table by organization; each service runs as a
least-privilege role with an exact column contract; evidence access is checked per person; model calls go through
one gateway with redaction. See [SECURITY.md](SECURITY.md).

## Layout

| Directory | Purpose |
|---|---|
| `backend/` | Python 3.12 domain, persistence, connectors, worker and FastAPI API; SQL migrations in `backend/migrations/` |
| `web/` | The product web app (Next.js, React, Tailwind) |
| `integrations/` | Teams app and Slack app packages and setup guides |
| `evaluation/` | Offline evaluation suites (answers, capture accuracy) with CI gates |
| `ops/` | Load, crash and backup drills |
| `infrastructure/` | Container images, security gates, AWS staging templates |
| `tests/` | Unit, database and API tests |
| `docs/` | Product, architecture decisions, engineering progress, operations |
| `frontend/` | The first dependency-free prototype; superseded by `web/` and kept only for its contract tests |

## Running it

Backend tests (Python 3.12; without a database the database tests are skipped):

```
python3.12 -m venv .venv && .venv/bin/pip install -r backend/requirements-db.txt -r backend/requirements-api.txt -r backend/requirements-parsers.txt
PYTHONPATH=backend/src .venv/bin/python -m unittest discover -s tests
```

With PostgreSQL 16 + pgvector, set `RULELEDGER_TEST_DATABASE_URL` to an isolated test database; each test creates and
drops its own schema. OCR tests also need `tesseract-ocr` and `poppler-utils`.

Evaluation: `PYTHONPATH=evaluation:backend/src python -m ruleledger_eval run --database-url ...` and `... capture`.

Web app: see [web/README.md](web/README.md) (`npm ci`, `npm run dev`; `npm run test:e2e` runs against a synthetic API).

A synthetic end-to-end staging stack (database, API, worker, screening) runs with `docker compose -f compose.staging.yml`;
see [docs/operations/DEPLOYMENT.md](docs/operations/DEPLOYMENT.md).

## Contributing

Read [AGENTS.md](AGENTS.md) and [CONTRIBUTING.md](CONTRIBUTING.md). Changes to rule semantics, evidence, permissions,
model policy or the database schema need an ADR and regression tests. Synthetic data only.
