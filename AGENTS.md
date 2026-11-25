# Product engineering instructions

- Treat this directory as an independent repository. Do not modify the parent MVP or its database as part of Ruleledger work.
- Read the charter, migration assessment and engineering workflow before implementation. Port proven components deliberately, not as a bulk copy.
- Use a generic domain model. AP is an optional module. Keep temporal validity, authority, business applicability and access permissions independent.
- Keep customer data, credentials and raw sensitive model inputs out of source control, tests and telemetry. No real cloud or model calls in default tests.
- Do not claim a planned capability is implemented or production-ready. Document evidence and gaps. Keep application changes small and tested.
