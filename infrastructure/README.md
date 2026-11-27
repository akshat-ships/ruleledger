# Infrastructure

First isolated synthetic staging setup: from the repository root, run `export RULELEDGER_STAGING_DB_PASSWORD="$(openssl rand -hex 32)"` once per fresh staging database, then `docker compose -f compose.staging.yml up --build -d --wait`. Requires Docker with Compose. Open `http://127.0.0.1:8765/`. No real provider calls or customer data.

To connect the interface to the synthetic backend, use Workspace settings with workspace ID `people-operations` and a synthetic employee token from `docker compose -f compose.staging.yml exec -T api python -c 'import json; print(json.load(open("/runtime/api/tokens.json"))["employee"])'`. Use `owner` or `reviewer` to explore the separate human workflows. Tokens are local synthetic credentials only; do not share them. Start a fresh browser session on identity change. The API and worker roles are provisioned by bootstrap, not supplied with migration credentials.

Run the automated workflow with `docker compose -f compose.staging.yml exec -T api python -m ruleledger.staging_smoke` on a fresh stack. Stop services with `docker compose -f compose.staging.yml down` (preserves staging data). Only if you intentionally want to discard all synthetic staging data and tokens, use `down --volumes` on this exact Compose project. See ADR-026. No AWS resources created.
