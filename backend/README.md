# Backend

`src/ruleledger/domain/` contains the first dependency-free domain contracts: valid time, recorded time, evidence, claim identity, and business applicability. These predicates do not authorize access or publish knowledge. Future application and persistence modules will enforce those operations. Migrate incrementally from the legacy MVP with tests. Do not copy its demo configuration or expose its demo API directly to customers.

The first internal PostgreSQL publication adapter and schema are in `src/ruleledger/persistence/` and `migrations/`. Install `requirements-db.txt` in a separate environment for the opt-in integration tests. Set `RULELEDGER_TEST_DATABASE_URL` only to a fresh disposable PostgreSQL database; the default suite skips these tests. No customer-facing API exists. See ADR-002 for limitations.

The authenticated read-only API is an internal validation artifact. Install `requirements-api.txt` in an isolated environment; explicitly configure `RULELEDGER_ORGANIZATION_ID`, `RULELEDGER_ISSUER`, `RULELEDGER_AUDIENCE`, `RULELEDGER_PUBLIC_KEY_FILE`, and `RULELEDGER_DATABASE_URL` for a disposable database and approved test identity. Run `PYTHONPATH=backend/src uvicorn ruleledger.api.main:create_app --factory --host 127.0.0.1` from the repository root. The lookup database role must be a non-owner with active RLS and narrow SELECT privileges. No production or legacy database should be configured. See ADR-005 for remaining deployment gates.

`src/ruleledger/ingestion/` now contains internal source/revision registration, bounded text parsing, and fenced durable jobs. It does not expose an upload API or create claims, grants, or publications. Only synthetic material is permitted until ADR-006 production gates are met.

Install `requirements-parsers.txt` for native CSV/Office/layout-aware text-layer PDF coverage (pdfminer.six positions, ADR-067) (CSV uses only the standard library). See ADR-007 for limitations and commercial dependency rationale. No external upload or OCR fallback is enabled.

`ai/gateway.py` and `ingestion/extraction.py` provide an opt-in injected Bedrock adapter and bounded proposal validation. `ingestion/proposals.py` stages model proposals for explicit owner mapping and independent approval. Default tests use only synthetic fixtures; see ADR-008 before any live inference.

`domain/intelligence.py` and `persistence/catalog.py` add owner-approved claim labels/topics, advisory mapping and comparison, and source-rank-aware conflict inspection. No automatic merge or authority override. See ADR-009.

The authenticated `/v1/workspaces/{workspace_id}/search` route exposes bounded lexical matching of authorized, published statements and citations. It reports matching evidence or abstention, not a generated answer. The internal extractive selector is synthetic-only; see ADR-010.

`persistence/hybrid.py` adds internal exact pgvector search, embedding indexing and reciprocal-rank fusion. The database baseline now requires pgvector in addition to PostgreSQL 16. The public API remains lexical-only; see ADR-011 for deployment gates.

The worker runtime is executable with `PYTHONPATH=backend/src python -m ruleledger.worker --lane ingestion --factory deployment_config:build_worker`. The factory is trusted deployment code returning `WorkerConfig` for one approved organization; no default deployment factory, credentials or live service are supplied. Use separate `connector`, `ingestion` and `answer` lanes for isolation or `all` for a synthetic demo. `--once` runs one bounded pass. See ADR-022 before configuring any live environment.

The optional employee answer API uses `RULELEDGER_ANSWER_DATABASE_URL` for a separately provisioned request-only role. POST `/v1/workspaces/{workspace_id}/answers` accepts `request_key`, `question`, `valid_at`, `known_at` and optional `context`. GET on the collection lists own requests; GET `/{job_id}` retrieves current authorized results. See ADR-023 for the role contract and remaining deployment gates.
