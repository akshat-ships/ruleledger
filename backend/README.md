# Backend

`src/ruleledger/domain/` contains the first dependency-free domain contracts: valid time, recorded time, evidence, claim identity, and business applicability. These predicates do not authorize access or publish knowledge. Future application and persistence modules will enforce those operations. Migrate incrementally from the legacy MVP with tests. Do not copy its demo configuration or expose its demo API directly to customers.

The first internal PostgreSQL publication adapter and schema are in `src/ruleledger/persistence/` and `migrations/`. Install `requirements-db.txt` in a separate environment for the opt-in integration tests. Set `RULELEDGER_TEST_DATABASE_URL` only to a fresh disposable PostgreSQL database; the default suite skips these tests. No customer-facing API exists. See ADR-002 for limitations.
