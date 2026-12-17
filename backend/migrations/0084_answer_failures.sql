-- Why an answer attempt failed (M51, ADR-122), so people are told the truth instead of "something went wrong", and
-- an AI outage is never shown as "the rules don't cover this". Cleared when an answer is delivered.
--   ai_unavailable: the model provider did not respond or returned an error (retried, then failed)
--   ai_busy:        the per-minute call limit was reached (waits a minute, retried)
--   ai_limit:       the monthly AI spending limit is reached (not retried)
--   ai_off:         AI is not set up or switched off for this organisation (not retried)
--   error:          anything else (retried, then failed)
ALTER TABLE answer_jobs ADD COLUMN failure text
    CHECK (failure IS NULL OR failure IN ('ai_unavailable','ai_busy','ai_limit','ai_off','error'));
