# ADR-106 — Owner corrections become a private evaluation set; held-out sets are sealed

M30.

**Context.** The capture suite (ADR-091) is 302 messages we wrote ourselves, so it shares our blind spots, and its
final numbers are tuned. Two things would make accuracy claims trustworthy: examples drawn from the system's real
failures, and a held-out set nobody tuned against. Both involve customer text, which AGENTS.md keeps out of source
control, tests and telemetry. The evaluation harness must also never be read by application code (ADR-082).

**Decision.**

- *Corrections export.* `python -m ruleledger.admin export-corrections --workspace … --by <owner> --since … --until …
  --out <path>` writes a workspace's owner corrections in the capture-suite format:
  - each proposal the owner staged, with the staged value, client and start date as the truth, what the model
    proposed beside it, and the fields the owner changed (`corrected`);
  - each unchecked item (ADR-105) judged a real change (`missed_then_confirmed`) or not a change
    (`flagged_not_a_change`), unless it was staged and already exported as a proposal.
  The export redacts identifiers exactly as before any model call, withholds the company name, authors and source
  ids (an opaque hash `ref` remains), is refused for anyone but an active owner of the workspace, is audited
  (`export_corrections`), and refuses to write inside this repository. The summary gives, per field, how often owners
  changed the model's value, client and date: a field changed often is a prompt problem to fix, not a person's.
- *Running it.* The harness accepts suites with `parts: ["extraction"]`: no date phrases or grouping labels exist for
  real corrections, so only extraction is scored, with a breakdown by origin, and nothing is gated. It needs a model
  (`--bedrock-model`, or `--oracle` to check the file).
- *Sealing.* `ruleledger_eval seal <set> --ledger <ledger> --note …` records the set's SHA-256. Every run with
  `--ledger` is appended to the ledger and the report says whether it is the first run on that set (a held-out
  number) or a repeat (not one, with a pointer to run 1). Sealing the same content twice is refused; an edited file
  is a different, unsealed set. The ledger lives with the set, outside the repository.

**Rejected.** Writing corrections into `evaluation/suites/` automatically (customer text in source control).
Automatic synthetic rewriting of corrections (no reliable way to keep the failure while removing the content; a
person can do it per case). Gating on correction sets (they are small and drift; they are for reading).

**Consequences.** The product can now produce, per customer, the two numbers that matter: recall on changes the
model first missed, and a first-run number on a sealed set. Neither exists until a pilot runs and a live model is
called. Answer feedback (thumbs down) is not exported yet; it needs the answer suite's format and access fixtures.
