-- Messages sent to Ruleledger from Teams (M44, ADR-117): "Send to Ruleledger" on any message makes a submission, like
-- an expert reply or captured know-how. An owner accepts it into the ordinary path (screening, triage, extraction,
-- review) or rejects it; nothing forwarded changes knowledge by itself.
ALTER TABLE knowledge_submissions DROP CONSTRAINT knowledge_submissions_kind_check;
ALTER TABLE knowledge_submissions ADD CONSTRAINT knowledge_submissions_kind_check
    CHECK (kind IN ('expert_reply', 'know_how', 'forwarded_message'));
