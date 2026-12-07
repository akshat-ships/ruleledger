# ADR-107 — Answer trust: calibrated evaluation gates and owner measures

M31.

**Context.** An answer system fails in two unlike ways. Answering wrongly, or answering what the documents do not
cover, is dangerous: people act on it. Declining what it could answer is annoying: people go back to asking their
manager, which is the problem the product exists to remove. The evaluation suite (ADR-082) gated refusals on
uncovered questions (90%) and `answer_accuracy` (80%), but `answer_accuracy` counted a wrong answer and a refusal the
same way, so a model wrong on up to a fifth of answerable questions passed every gate. In the product, answer
feedback (M7e) and expert replies to not-covered questions (M6c) were recorded but never read back to owners.

**Decision.**

- *Evaluation gates.* Per run: `wrong_answers` (answerable questions answered wrongly) and `answered_uncovered`
  (questions the documents do not cover that were answered) are gated at zero; `coverage` (share of answerable
  questions answered) needs 80%; `abstention_precision` (share of all refusals that were right) is reported.
  `abstain_accuracy` stays as a reported rate; the zero gate on `answered_uncovered` is stricter. Tests feed the
  report deliberately bad results and require each gate to fail, including the case the old floor let through.
- *Owner measures* (Insights → Answers, `GET /governance/answer-trust`): questions answered, share not covered,
  share of rated answers marked "not right" and how many answers were rated, expert reply time (median and slowest
  one in ten) with how many are still waiting and the oldest; week by week, "not right" share beside how many changes
  were published, with a week highlighted when the share rose while changes were being published. Counts only: no
  question text, no names, nothing about who rated what. The governance role gains read access to
  `answer_feedback` for this.

**Rejected.** A single "trust score" (hides which error is happening). Alerting on the weekly rise (a few ratings
move the share a lot; it is a prompt to look, not an alarm).

**Consequences.** CI still runs scripted models, which pass every new gate trivially; the gates matter for live-model
runs (P4). The weekly reading is only as good as the share of answers people rate, which is shown beside it.
