# Backend

`src/ruleledger/domain/` contains the first dependency-free domain contracts: valid time, recorded time, evidence, claim identity, and business applicability. These predicates do not authorize access or publish knowledge. Future application and persistence modules will enforce those operations. Migrate incrementally from the legacy MVP with tests. Do not copy its demo configuration or expose its demo API directly to customers.
