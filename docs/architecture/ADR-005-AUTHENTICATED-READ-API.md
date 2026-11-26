# ADR-005 — Restricted authenticated lookup API

Proposed for internal validation only. Deployment configuration fixes organization, HTTPS issuer, audience, RSA public key and database URL; no caller-supplied tenant or principal. Validate signed RS256 access tokens using PyJWT, requiring expiry, issued-at, issuer, audience and subject plus explicit access-token type. Static key is a first testable adapter, not full enterprise SSO; real IdP token profile, JWKS rotation, session/credential lifecycle and customer acceptance remain pending.

Requests use a new read-only READ COMMITTED database transaction. Trusted deployment configuration sets organization context for RLS; policies cover every lookup table. The API refuses a database identity for which row security is inactive. Use a separately provisioned non-owner, non-bypass read role with SELECT only on the seven lookup tables; no write, migration, role administration or other data privileges. RLS is an organization fence, and the existing lookup applies current membership and every evidence grant. The GUC is set by trusted backend code, not an untrusted direct database client. Do not expose the database externally. Production grants, secure connection transport, deployment readiness and independent security review remain outstanding.

Only liveness and read-only exact claim lookup are exposed. No public upload, review/publish, RAG, connector, delivery or administration endpoints. Missing/denied claims return the same response. No model or external identity calls in tests. Authentication errors and service errors do not expose secrets or database details.

References: https://pypi.org/project/PyJWT/ ; https://fastapi.tiangolo.com/reference/security/ .
