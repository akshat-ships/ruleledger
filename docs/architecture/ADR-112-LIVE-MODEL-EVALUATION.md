# ADR-112 — Live-model evaluation from the administrator's machine, and a test pack for live windows

M36.

**Context.** The evaluation gates (ADR-107) ran only with scripted models, which pass them trivially; the README
planned the live run inside a deployed staging task. That ties model quality to infrastructure that exists only during
paid windows, and needs a task with Bedrock, an administrator database role and a way to fetch reports. Separately,
nothing let a person exercise the deployed product with documents whose correct answers are known.

**Decision.**

- `ruleledger_eval run` and `capture` take `--bedrock-policy <worker policy file>` and `--max-usd`. They build the
  models from the same policy file the staging workers use (routes, prices, price review date, inference-profile
  geography) and wrap them with production's `answer_models` and `GovernedModel`, so evaluation exercises the deployed
  call path. A `CappedLedger` replaces the database ledger: it reserves each call's ceiling, settles to actual cost,
  refuses past the cap, and the report records spend by stage. It runs from the administrator's machine with their
  own AWS credentials, against a local PostgreSQL with pgvector; never in CI (AGENTS.md). The Bedrock client retries
  throttling (evaluation only; throttled requests are not billed), or one throttled call would score as wrong.
- `evaluation/live-pack/`: Halden Instruments' sources rendered as real files (Word, PDF, Excel, email, transcript)
  by `build.py`, whose rules and dates match `suites/halden.json`, plus traps the suite does not hold, and
  `answer-key.csv` (what must appear, what must not, and which file it comes from). A test checks every file passes the
  upload signature check, the product's parsers find every suite rule, and the key names only real files.

**Consequences.** Model quality can be measured before any window is opened, for about $3 a run. Access by persona
is measured only by the suite; the window has one owner until people can be given roles there. Answers marked "not
right" are still labelled by hand into a held-out set and sealed (ADR-106).

**Rejected.** An evaluation lane in AWS (another task, role and secret for something that needs no AWS network).
Using the scripted numbers as a stand-in for model quality.
