-- When a proposed change takes effect (M10a). The model copies the words that say when ("from Monday",
-- "agle mahine se"); code resolves them against the moment the message was sent, in the workspace's time
-- zone, and records how sure that is. The approver sees the words, the resolved date and the basis.
ALTER TABLE workspaces ADD COLUMN time_zone text NOT NULL DEFAULT 'Asia/Kolkata'
    CHECK (time_zone ~ '^[A-Za-z]+(/[A-Za-z0-9_+-]+){0,2}$' AND length(time_zone) <= 64);
ALTER TABLE extraction_proposals ADD COLUMN effective_phrase text
    CHECK (effective_phrase IS NULL OR length(effective_phrase) BETWEEN 1 AND 200);
ALTER TABLE extraction_proposals ADD COLUMN effective_basis text NOT NULL DEFAULT 'unresolved'
    CHECK (effective_basis IN ('stated', 'resolved', 'ambiguous', 'unresolved'));
ALTER TABLE extraction_proposals ADD COLUMN effective_note text
    CHECK (effective_note IS NULL OR length(effective_note) BETWEEN 1 AND 200);
ALTER TABLE extraction_proposals ADD COLUMN effective_reference timestamptz;
UPDATE extraction_proposals SET effective_basis = 'stated' WHERE effective_date_hint IS NOT NULL;
ALTER TABLE extraction_proposals ADD CONSTRAINT extraction_proposals_effective_basis_date
    CHECK ((effective_basis = 'unresolved') = (effective_date_hint IS NULL));
