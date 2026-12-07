# ADR-105 — Unchecked extraction items go to the owner

M29.

**Context.** Extraction validates every item the model proposes: the quote must occur exactly in the named passage,
and the kind, date and typed value must be valid. An item that fails was dropped and counted (`rejected_items`,
migration 0041); nobody saw it. When every item in a run failed, the run raised "No supported proposals" and even the
count was lost: the owner saw only "Rule finding failed". The most common failure is a paraphrased quote, which is
exactly what a real change said informally looks like ("fyi from monday CN for northwind to be signed off by
controller only"). A dropped real change is a missed change, and nothing measured how often it happened.

**Decision.**

- Extraction keeps each dropped item with its reason, the passage only if the model named a real block of this
  document, a known kind, and the model's reading (normalised, at most 1,000 characters). Locators the document does
  not contain are discarded, so a model cannot point an owner elsewhere. A run whose items all fail is recorded with
  its drops instead of failing. `extract_proposals` (used where only checked proposals are wanted) still refuses such
  output.
- Drops are stored in `extraction_drops` (migration 0076; organization-fenced RLS) in the same transaction as the
  run's proposals; a re-run does not repeat an open drop for the same passage and reading.
- Owners who can read the revision now see them under Review → Found in sources, with the passage and reason, and
  decide in one step: *Not a change*, or *It's a real change*. A real change with a passage becomes an ordinary
  extraction proposal whose quote is the whole passage, so the evidence check holds by construction; the owner's
  wording is the statement, and staging and independent review are unchanged. Without a passage the judgement is
  recorded and no proposal is made. Both are audited. Model text is shown, never used as evidence.
- Measures (last 90 days, per workspace): items proposed, items dropped, drops surfaced, judged real, judged not a
  change. The judged-real rate among surfaced drops is the recall signal the deep-improvement plan asked for.
- Role contracts: the governance role reads `extraction_runs` and `extraction_drops`, updates only the decision
  columns, and inserts proposals with exactly the columns above; `extraction_proposals` gains an org-fenced INSERT
  policy (it had none, so only per-role staging policies allowed writes). The synthetic worker inserts drops.

**Rejected.** Confidence-scored routing (the model gives no calibrated confidence today; the reason codes are the
honest signal). Letting the owner edit the quote to make it match (the passage as evidence is simpler and cannot be
forged). Showing drops to reviewers (they review staged candidates, not raw extraction).

**Consequences.** Some noise reaches owners: drops that are genuinely not changes. The measures show how much; if the
not-a-change share is high for a prompt version, that is a prompt problem to fix with the evaluation suite, not
something to hide. Decisions are not yet fed back into the evaluation suite automatically.
