# ADR-044: Owner-initiated Microsoft connector onboarding

An authenticated workspace owner can request one explicit Microsoft drive/library collection by opaque ID. The request is durable, idempotent for the same collection and workspace, and records the requesting principal and time. It is isolated by organization and workspace, and the governance role may insert and read it but cannot modify or delete it.

Owner intent is not Microsoft consent. Requests are not connector connections, have no scheduler entries, fetch no data, and create no access grants. The interface shows `awaiting_admin_validation`, not connected. No credential or provider URL is accepted. The trusted operator must independently verify the tenant, selected collection, identity mapping, consent and delegated authorization broker before any activation. No activation path is implemented here.

Validation: synthetic database tests cover owner-only requests, workspace separation, retry idempotency, explicit consent, identifier validation and absence of active connections or schedules. Live Microsoft consent, broker integration, discovery, cancellation and operational activation remain pilot gates. No real provider calls or cloud resources are necessary for this increment.
