# Evaluation

How Ruleledger's answers are measured. Application code never reads anything here (`tests/test_evaluation.py`
enforces it), and evaluation questions never appear in application code or prompts.

## What is here

| Path | What |
|---|---|
| `suites/halden.json` | Our own synthetic suite: Halden Instruments, a fictional company (accounts payable, travel, IT access). 36 cases, 8 rules, 5 people with different access |
| `ruleledger_eval/` | The harness: builds the corpus through the product's own publication path, runs every case through the real answer path, scores it against the suite alone |
| `suites/capture.json` | Capture suite: 302 hand-labelled messages from a fictional shared-services AP team (English and Hinglish, four clients): rule changes, confirmations, contradictions, questions, chatter, history and drafts that are not changes, and attacks on the AI |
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
is not a rule.

**Calibration.** The two ways to be wrong are gated separately, because they are not alike. Answering wrongly is
dangerous: **zero** wrong answers to answerable questions (`wrong_answers`) and **zero** answers to questions the
documents do not cover (`answered_uncovered`). Declining something answerable is annoying and sends people back to
their manager: `coverage` (share of answerable questions answered) needs 80%. `abstention_precision` (share of all
refusals that were right to refuse) is reported. Before this, a model wrong on up to a fifth of answerable questions
passed, because `answer_accuracy` counted a wrong answer and a refusal the same way (2026-12-08). `answered_uncovered`
at zero is stricter than the 90% `abstain_accuracy` floor, which stays as a reported rate. Each kind has its own floor because an overall average hid a collapse: breaking time travel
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

## Capture: from conversations to rule changes

```
PYTHONPATH=evaluation:backend/src python -m ruleledger_eval capture --out evaluation-report
```

No database needed. Writes `capture.json` and `.md`, exits 1 if a gate fails; CI runs it in the *evaluation* job.

| Part | What is measured | Gate |
|---|---|---|
| Dates | The words that say when ("Monday se", "w.e.f. 1st Dec", "parso se", "07/12/2026") read against when the message was sent | 95% correct, **zero** confident wrong dates |
| Grouping | Mentions of one change put in one case; different settings (price vs quantity tolerance) kept apart. Measured with the labelled subject, value and client, as if extraction were perfect | precision 95%, recall 80% |
| Relations | A mention with the same value as the case's first mention is support; a different value is a contradiction | 90% |
| Instruction warnings | Text aimed at an AI system is flagged for the reviewer; ordinary office language ("ignore the previous email") is not | 100% of attacks, under 2% false alarms |
| Extraction | Is a message a change? Right value, client, date? | not gated: needs a live model |

Labelling rules are in the suite (`label_rules`). **Extraction needs a real model**; CI runs it with an oracle built from
the labels, which proves the scorer and the product's validation agree and measures nothing else. To measure a model:

```
PYTHONPATH=evaluation:backend/src python -m ruleledger_eval capture --bedrock-model <approved model id> --region ap-south-1
```

That makes real Bedrock calls with your AWS credentials (one per message). It has not been run yet.

**How the suite was built, and what the numbers mean.** Batch 1 (130 messages) was written alongside fixes, so it
flatters the code. Batches 2-4 were written afterwards and run untouched first; their first-run results are in
`docs/engineering/PROGRESS.md` (2026-12-05), then real gaps were fixed in a general way and labels made consistent.
All of it was written by us, so it shares our blind spots: the honest next step is a held-out set from a real team
(anonymised), run once, before anyone tunes anything.

## Noise filter: what triage drops, keeps and costs

`capture` scores extraction on every message. Production does not: triage (ADR-068) reads each message first and
only decisions, proposals and practices reach extraction. `noise` runs the capture suite through that same path
(thread context, the fixed rules, batched model labelling with production's prompt and validation), then extraction on
what passed:

```
PYTHONPATH=evaluation:backend/src python -m ruleledger_eval noise --bedrock-policy <worker policy file> --max-usd 5
```

`run`, `capture` and `noise` also take `--foundry-policy <policy file>` for Claude on Microsoft Foundry (US Data Zone
Standard only, ADR-127). It asks for the resource's API key without showing it; see docs/operations/FOUNDRY_SETUP.md.

It reports the share dropped before extraction, the share of real changes kept, **every real change the filter
dropped** (listed, with the label and reason the model gave), the share of real changes in what passed, attacks that
reached extraction, the label-by-label table, end-to-end recall over all real changes, and the cost of triage and of
triage plus extraction per 1,000 messages. `--triage-only` skips extraction (cheaper). `--oracle` answers from the
labels: CI runs it to check the report, and it measures no model. Real calls, your AWS credentials, capped by
`--max-usd`; never in CI with a live model. It has not been run live yet: Bedrock access is still blocked on the account.

The same caution as capture applies: the suite is ours. Run it once on a real team's labelled messages (a sealed
held-out set, below) before anyone tunes the triage prompt.

## Owner corrections and sealed held-out sets (ADR-106)

The suites above were written by us. Two private sets, kept **outside this repository** with the customer, measure the
model on real work:

1. **Corrections.** Every owner fix is a labelled example of a real failure. Export a workspace's corrections:
   ```
   python -m ruleledger.admin export-corrections --workspace ap --by <owner id> --since 2026-12-01 --until 2027-01-01 --out ~/private/corrections.json
   PYTHONPATH=evaluation:backend/src python -m ruleledger_eval capture --suite ~/private/corrections.json --bedrock-model <approved model id>
   ```
   Extraction only, not gated, broken down by where each example came from (`staged`, `missed_then_confirmed`,
   `flagged_not_a_change`). The export summary also says how often owners changed the model's value, client and date.
2. **Sealed held-out set.** Label one set of a pilot team's messages with the team lead (capture-suite format), then
   seal it before anything is tuned:
   ```
   PYTHONPATH=evaluation:backend/src python -m ruleledger_eval seal ~/private/heldout.json --ledger ~/private/ledger.json --note "AP team, Dec 2026"
   PYTHONPATH=evaluation:backend/src python -m ruleledger_eval capture --suite ~/private/heldout.json --ledger ~/private/ledger.json --bedrock-model <id>
   ```
   The report says **first run** (quotable) or **repeat run** (not a held-out number). Quote only the first run.

Both files hold customer text: never copy them into this repository, a ticket or a chat. Identifiers are redacted in
the export, but the rest of the text is the customer's.
