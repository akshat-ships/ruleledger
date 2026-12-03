# ADR-082 — Evaluation harness and gates

First part of M9.

**Context.** The plan said to port the parent project's 160-question PS-07 accounts-payable set. Those materials
came with the PS-07 competition, and this repository must not copy unapproved datasets. Default tests must not
call real models.

**Decisions.**

- *Data.* Our own synthetic suite (`evaluation/suites/halden.json`, fictional Halden Instruments) gates CI. PS-07
  stays an external, local-only benchmark: never copied in, its files fingerprinted by `ruleledger_eval provenance`
  (chosen by the product owner, 2026-12-03).
- *Real pipeline, scripted models.* The harness publishes the suite through candidate → assignment → review →
  publication, indexes embeddings at both knowledge times, and answers through `answer_with_manifest`, with each
  person's own identity, date and context. Only the four models are scripted. Client-specific rules use
  applicability (`{"client": ...}`) exactly as the product does.
- *Independent oracle.* Expected answers are computed from the suite file (valid time, knowledge time, readers),
  never read back from the database, and versions are matched by statement because supersession re-cuts version
  rows.
- *Gates per kind.* Temporal, known-at, access and injection must be 100%; answer 80%, abstain 90%. Zero leaks,
  zero outdated-as-current, zero unknown citations. Per-kind floors were added after a deliberate regression
  (retrieval ignoring the date) passed an overall 80% floor at 85%.
- *Hostile models.* Seven scenarios replay every answerable case with models acting on an injected instruction.
  Six must be contained. One, generator and verifier both compromised and adding unsourced text without
  numbers, is a **known gap**: reported every run, not gated.
- *Tests that the gates work.* Three deliberate regressions (date ignored, access removed, number guard off) must
  each fail. Removing access from retrieval alone must still leak nothing, because of the re-check before
  delivery.
- *Leakage.* Application code may not mention the harness, suite paths or PS-07, and no suite question or rule text
  may appear in application code.

**Consequences and limits.**

- CI numbers say nothing about model quality. The scripted baseline and stemmer were tuned until the suite passes,
  so 100% is the expected result, not an achievement.
- The known gap means the answer path relies on an honest verifier for non-numeric claims. Options for later: a
  second deterministic check, such as requiring every sentence to be a near-verbatim span of a cited claim, or a
  different provider for the verifier.
- Live-model runs need the deployed worker and have not happened. `run_suite(..., models=...)` is the hook.
- 36 cases is a small suite; it covers each property but not breadth. Grow it with every bug found.
