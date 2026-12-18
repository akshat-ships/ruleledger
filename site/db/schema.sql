-- The nekora.app site's own database (M56): access requests, onboarding and the console's audit trail.
-- Separate from every Ruleledger deployment: it never holds a customer's documents or rules.
-- Idempotent: `npm run db:migrate` can be re-run safely.

CREATE TABLE IF NOT EXISTS access_requests (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    created_at timestamptz NOT NULL DEFAULT now(),
    name text NOT NULL CHECK (length(name) BETWEEN 2 AND 120),
    work_email text NOT NULL CHECK (length(work_email) BETWEEN 3 AND 254),
    company text NOT NULL CHECK (length(company) BETWEEN 2 AND 160),
    role_title text NOT NULL CHECK (length(role_title) BETWEEN 2 AND 120),
    company_size text NOT NULL,
    team text NOT NULL,
    suite text NOT NULL,
    message text NOT NULL DEFAULT '' CHECK (length(message) <= 2000),
    personal_email boolean NOT NULL,
    privacy_version text NOT NULL,          -- the privacy notice the sender agreed to
    address_tag text NOT NULL,              -- keyed hash of the sender's network address, for rate limits only
    status text NOT NULL DEFAULT 'new' CHECK (status IN ('new','approved','declined')),
    decided_by text,
    decided_at timestamptz,
    decision_note text CHECK (decision_note IS NULL OR length(decision_note) <= 2000),
    CHECK ((status = 'new') = (decided_at IS NULL))
);
CREATE INDEX IF NOT EXISTS access_requests_recent ON access_requests (created_at DESC);
CREATE INDEX IF NOT EXISTS access_requests_tag ON access_requests (address_tag, created_at);
CREATE INDEX IF NOT EXISTS access_requests_email ON access_requests (work_email, created_at);

CREATE TABLE IF NOT EXISTS onboarding (
    request_id uuid PRIMARY KEY REFERENCES access_requests(id) ON DELETE CASCADE,
    tenant jsonb NOT NULL DEFAULT '{}'::jsonb,   -- fields of the deployment's tenant block, filled in as they arrive
    steps jsonb NOT NULL DEFAULT '{}'::jsonb,    -- step key -> {"by": operator, "at": time, "note": text}
    updated_by text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS console_sign_in_failures (
    email text NOT NULL,
    address_tag text NOT NULL,
    at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS console_failures_recent ON console_sign_in_failures (email, at);
CREATE INDEX IF NOT EXISTS console_failures_tag ON console_sign_in_failures (address_tag, at);

CREATE TABLE IF NOT EXISTS console_audit (
    id bigserial PRIMARY KEY,
    at timestamptz NOT NULL DEFAULT now(),
    operator text NOT NULL,
    action text NOT NULL,
    request_id uuid,
    details jsonb NOT NULL DEFAULT '{}'::jsonb
);
