# ADR-091: Measuring capture accuracy, and warning about text aimed at the AI

Status: accepted (M11, 2026-12-05)

## Context

The case company's competitors are said to reach 70-75% accuracy, and the problem starts in conversations: a change
agreed in a Teams thread in Hinglish, confirmed by email, contradicted later. We measured answers (halden.json)
but nothing about capture, so we could not say how often a change is found, dated and grouped correctly. Separately,
anyone who can post in a connected channel can write text aimed at the extraction model.

## Decision

- A capture suite of hand-labelled messages (`evaluation/suites/capture.json`, fictional company, written by us)
  with written labelling rules. The deterministic parts (date reading, grouping and relations, instruction warnings)
  are scored on the product's own functions and gated in CI; extraction is scored only with a live model, on
  request, never in CI.
- Gates are per part, with zero tolerance for a confident wrong date, and the tests break the product on purpose
  (a matcher that merges everything, a resolver that guesses today, no warnings) to prove each gate fails.
- **Instruction warnings.** `domain.instructions.instruction_like` flags text that tries to steer the system
  (ignore previous instructions, special modes, speaking as the system, approve or skip checks, hiding things from
  reviewers, addressing the AI). A proposal whose source passage is flagged carries the reasons, and the owner sees a
  warning. Nothing is dropped: extraction already treats sources as evidence, needs exact quotes and human approval;
  the warning makes an attempt visible instead of silently ignored.
- Matching changes found by the suite: a name's leading qualifier and its setting noun must not clash ("price
  tolerance" vs "quantity tolerance", "signature threshold" vs "claim limit"); words common to many settings
  ("required", "invoice", "amount") do not make two names the same; client names in a name are ignored;
  a few synonyms (mandatory/required, cap/limit, sign-off/approval, applies/applicable).
- Dates found missing: "ab se" (from now), "parso se" (day after tomorrow; "parso" alone is ambiguous), "new FY".

## Consequences

- Known gap kept visible: a case closes after 30 days without a mention, so a change confirmed 32 days after it
  was raised starts a new case (one pair in the suite).
- Relations compare with the case's first value, so a mention agreeing with a later revision shows as a
  contradiction of the original proposal. That is what the reviewer must see, but it can read oddly.
- The suite is ours; real accuracy needs a held-out set from a real team and a live model run.
