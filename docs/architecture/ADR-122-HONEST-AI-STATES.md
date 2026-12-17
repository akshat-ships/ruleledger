# ADR-122: Honest states when AI is unavailable

Status: accepted (M51, 2026-12-18)

## Context

When the model provider failed, a question was retried three times and then shown as "The answer could not be
prepared. Try again." Budget denials failed at once with the same text. With no worker running (the current state
while Bedrock access is blocked) a question just spun until "taking longer than usual". People couldn't tell an
outage from their own mistake, and owners couldn't tell it from the rules not covering the question.

Two related defects:

- The per-minute call limit raised the same `BudgetDenied` as the monthly limit. A burst of questions in one minute
  failed them all for good.
- A burst of extraction work marked documents' rule finding as failed.

## Decision

- An answer attempt records why it failed (`answer_jobs.failure`), and the record is cleared when an answer is
  delivered.
  - `ai_unavailable`: the provider didn't respond. Retried after 20 s, three attempts in all.
  - `ai_busy`: the per-minute limit. Waits 60 s and is retried.
  - `ai_limit`: the monthly AI budget is used up. Not retried.
  - `ai_off`: AI isn't set up or is switched off. Not retried.
  - `error`: anything else. Retried.
- `QuotaReached` and `RateLimited` (both subclasses of `BudgetDenied`) separate the two limits.
- Extraction waits on `RateLimited` without using up an attempt, so a busy minute never fails a document.
- The poll returns `{status: queued, retrying, attempts}` while retrying, and `{status: failed, reason}` at the
  end. Ask says what is happening while it waits ("The AI service didn't respond. Trying again (attempt 2 of 3)").
  When it gives up, it says what happened, that nothing was guessed, and, for an outage, that this doesn't mean the
  rules don't cover the question. A provider failure never produces the "not covered: ask an expert" card. That card
  is only for a question the approved rules don't answer.
- `GET /answer-service` gives any workspace member the current state, worked out from that workspace's questions in
  the last 15 minutes: `unavailable`, `limit`, `off`, or `delayed` (a question nobody has started on for two
  minutes). Each state lasts until a later question is answered. Ask shows it above the question box, so people
  know before they wait. Counts and times only.
- Admin → Service health shows AI calls in the last hour and how many failed, alongside the budget used.

## Consequences

- An outage reads as an outage. "Not covered" keeps its meaning, which matters because it routes work to experts.
- The service state comes from recent questions, so a quiet workspace learns of an outage from its first question.
  That question is still told the truth.
- Model output that can't be verified (bad JSON, an unsupported sentence) still abstains to "not covered". That
  is a judgement about the answer, not an outage.
