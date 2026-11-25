# ADR-002 — Organization-scoped PostgreSQL publication

Status: proposed for review. Initial synthetic vertical slice only.

Composite organization/workspace foreign keys preserve ownership of claims, sources and evidence. Identity, source permission, and applicability remain separate concerns. A transaction locks a candidate, validates an active independently assigned reviewer, verifies evidence exists, inserts publication/version/evidence atomically, and uses a PostgreSQL exclusion constraint to prohibit overlapping dual-clock versions of a stable claim. A failed insert rolls back publication. An identical reviewer retry returns the prior publication ID. This slice supports initial publications/disjoint intervals; controlled supersession, correction and claim-identity governance are next.

No public endpoint, IdP validation, ACL synchronization, RLS or runtime DB-role enforcement is implemented yet. Workspace source assignment is not document access. The internal function assumes an already authenticated caller, and must not be exposed to customer data. Candidate immutability and versioned review, authenticated identity, provenance access, retention, temporal correction and migration tooling remain release gates. The SQL migration is for a fresh database, not legacy or production deployment. Test only against a dedicated disposable database, never the hosted MVP.

CI uses a dedicated PostgreSQL 16 service, with synthetic fixtures and a separate disposable schema per test. Local database startup was blocked by the environment's filesystem permissions; the default local suite passes with the database tests skipped. The integration CI job must pass before merge.
