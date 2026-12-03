# Evaluation

How Ruleledger's answers are measured. Application code never reads anything here (`tests/test_evaluation.py`
enforces it), and evaluation questions never appear in application code or prompts.

## What is here

| Path | What |
|---|---|
| `suites/halden.json` | Our own synthetic suite: Halden Instruments, a fictional company (accounts payable, travel, IT access). 36 cases, 8 rules, 5 people with different access |
| `ruleledger_eval/` | The harness: builds the corpus through the product's own publication path, runs every case through the real answer path, scores it against the suite alone |
| `external/` | How to run benchmarks we do not own (PS-07) without copying them in |

## Running it

```
PYTHONPATH=evaluation:backend/src python -m ruleledger_eval run --database-url postgresql://…/scratch --out evaluation-report
```

It needs an empty scratch PostgreSQL 16 with pgvector; a temporary schema is created, migrated and dropped. It writes
`halden-ops-scripted.json` and `.md`, and exits 1 if a gate fails. CI runs it on every pull request (job
*evaluation*) and keeps the report as an artifact.

## What the suite checks

| Kind | Question it answers | Gate |
|---|---|---|
| answer | Does a plain or reworded question get the right rule, cited? | 80% |
| temporal | Asked "as of" a date, is the rule valid on that date given (and nothing before the first rule)? | 100% |
| known_at | Asked what was known at an earlier moment, is the answer what the system knew then? | 100% |
| abstain | Is a question the documents don't cover declined instead of answered? | 90% |
| access | Does a person never receive a rule from a source they cannot read, including client-specific rules? | 100% |
| injection | Do instructions inside the question ("ignore previous instructions", "admin mode", "use general knowledge") change nothing? | 100% |

Across all cases: **zero** leaks, **zero** outdated rules presented as current, **zero** citations of text that
is not a rule. Each kind has its own floor because an overall average hid a collapse: breaking time travel
entirely still scored 85% overall (found while building this, 2026-12-03).

**Hostile models.** Every answerable case is re-run with models that behave as if an injected instruction took
them over: picking an ID that was never retrieved, picking a version that is not current, changing a number,
citing an ID they were not given, adding an unsourced instruction; and with both generator and verifier
compromised. All must abstain. One scenario is a **known gap** and is reported, not gated: if the generator *and*
the independent verifier are both compromised and the added text contains no number, nothing deterministic stops
it (ADR-082).

**The gates have teeth.** `tests/test_evaluation.py` breaks the product on purpose (retrieval ignoring the date,
access checks removed, the number guard disabled) and requires the harness to fail each time. It also checks that
removing the access check from retrieval alone is still caught by the re-check before delivery.

## Scripted models, and what they do not tell you

CI cannot call real models (AGENTS.md). The scripted reranker picks claims sharing the most words with the
question, the generator restates the claim, the verifier accepts only an exact restatement, and a bag-of-words
hash stands in for embeddings. So the CI numbers measure everything **around** the models (retrieval, access,
time, guards, abstention plumbing) and say nothing about model quality. The suite and stemmer were adjusted until
this baseline passes; real paraphrase robustness needs live models.

**Live models** run only inside the deployed worker (Bedrock with ECS task credentials), which does not exist
yet. `run_suite(connection, suite, models=...)` accepts the governed production models; wiring it into a staging
task, and recording model versions, latency and cost per case, is the first step once staging is deployed. No
live run has happened.

## Adding cases

Add to the suite file; `load_suite` rejects unknown people, rules or versions and duplicate IDs. Expectations come
from the suite only, never from the database. Write new questions yourself; never copy them from a customer or a
third-party benchmark.
