-- Internal budget policy and metadata-only usage ledger, in USD nanodollars.
CREATE TABLE inference_budgets (
    organization_id text PRIMARY KEY REFERENCES organizations(id),
    monthly_limit bigint NOT NULL CHECK (monthly_limit BETWEEN 0 AND 1000000000000000),
    calls_per_minute integer NOT NULL CHECK (calls_per_minute BETWEEN 0 AND 10000)
);
CREATE TABLE inference_usage (
    organization_id text NOT NULL REFERENCES inference_budgets(organization_id),
    id text NOT NULL,
    created_at timestamptz NOT NULL,
    stage text NOT NULL CHECK (stage IN ('embedding','rerank','generate','verify','extract')),
    model_id text NOT NULL,
    reserved bigint NOT NULL CHECK (reserved>0),
    charged bigint NOT NULL CHECK (charged>=0),
    status text NOT NULL CHECK (status IN ('reserved','completed','uncertain','overrun')),
    input_tokens integer CHECK (input_tokens>=0),
    output_tokens integer CHECK (output_tokens>=0),
    PRIMARY KEY (organization_id,id)
);
CREATE INDEX inference_usage_time ON inference_usage(organization_id,created_at);
ALTER TABLE inference_budgets ENABLE ROW LEVEL SECURITY;
ALTER TABLE inference_usage ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON inference_budgets USING (organization_id=current_setting('ruleledger.organization_id',true)) WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
CREATE POLICY organization_scope ON inference_usage USING (organization_id=current_setting('ruleledger.organization_id',true)) WITH CHECK (organization_id=current_setting('ruleledger.organization_id',true));
