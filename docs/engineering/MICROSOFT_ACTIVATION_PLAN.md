# Microsoft connection activation — engineering plan (proposed)

30 November 2026. Baseline: local `e3f5a5b`, GitHub `main` merge `c6475218323b5fab477cb46e6ec52b4947052434`; identical Git tree `09f7223b6e2a708094121cd439038ebc6bc83a50` verified after PR #68. All nine distinct CI checks passed on that PR. No live customer integration or deployment is established.

## Goal and existing implementation

Enable an owner-requested, independently reviewed Microsoft document collection only after machine-verified tenant, collection, permitted application access and approved employee identity/consent. Use the existing connector scheduler, ingestion, access grants, review and answer path. No other providers, broad group resolution, Teams messages or transcripts in this milestone.

Existing components: `persistence/connector_onboarding.py` records intent and immutable administrator attestation; `persistence/connectors.py` registers connections/schedules and revokes grants; `ingestion/microsoft_transport.py` implements tenant-bound app credentials and selected-drive transport; `ingestion/microsoft_access.py` specifies `DelegatedBroker` and verifies individual delegated access; `worker.py` already has a connector lane. ADR-019 limits pilot to five explicitly approved people. ADR-045 stops at `awaiting_broker_validation`. `aws_runtime.py` only enables ingestion and answer lanes; no live Microsoft worker is deployed.

## Proposed trust boundary (decision pending)

Prefer a deployment-owned broker component implementing the existing `DelegatedBroker` contract, with a dedicated credential storage boundary and separately authorized connector worker. Avoid treating an operator's checkbox or an employee email as a verified grant. The broker receives trusted identity mappings and explicitly consented employee credentials; application-only access never substitutes for delegated access. Prefer maintained Microsoft identity SDKs for authorization code exchange and token cache rather than hand-rolling OAuth. The exact approved application registrations, delegated scopes and selected-resource permission assignment must be tested against an authorized tenant before live enablement. Never broaden permissions as fallback.

Alternative: a separate external broker service providing the same narrow contract. This favors credential isolation and independent deployment, but adds service operation, authenticated service calls and availability concerns. The core activation interface should be independent of either implementation.

## Data and activation flow

```mermaid
flowchart TD
    A[Owner intent] --> B[Independent admin attestation]
    B --> C[Broker validation]
    C --> D{Current consent and access proven?}
    D -->|No| E[Inactive; visible reason]
    D -->|Yes| F[Atomic activation and schedule]
    F --> G[Existing scoped sync]
    G --> H[Existing governed intake]
    H --> I[Permission-aware answers]
    F --> J[Disconnect or consent loss]
    J --> K[Revoke grants and fence work]
```

Keep request and review history immutable. Add a narrow activation record binding organization, workspace, request, provider tenant, selected collection, trusted broker registration and connection ID; store only non-secret references and verification status. Exact values and timestamps come from the trusted service, not arbitrary client fields. No activation when review is rejected/missing, requesting owner or operator is inactive, collection mismatches, approved cohort is empty, or credential/permission proof is unavailable. Treat remote calls outside database transactions; recheck current state inside the activation transaction. Idempotent retries must not create multiple connections or schedules. A disconnect invalidates in-flight work and grants via existing generation fencing, and stops credential use for that connection. Durable audit events and safe diagnostics must not include tokens or raw sensitive provider responses.

## Implementation sequence (proposed, not executed)

| Gate | Work | Acceptance |
|---|---|---|
| A | Activation persistence, trusted service interface, migration and immutable binding; no public activation route | Disposable PostgreSQL tests: approved exact request links to one connection/schedule; retry is idempotent; invalid/revoked state denied; transaction rollback leaves no partial activation |
| B | Broker contract adapter and approved identity/consent lifecycle | Synthetic identity/provider fixtures: correct tenant and subject, absent/expired consent, interactive reauthentication, credential unavailable, rotation; no plaintext tokens in ordinary database rows, logs or API |
| C | Approved Microsoft app and delegated SDK integration and explicit worker factory | Mock provider and worker contracts; no live account access; existing per-resource verification and revocation remain mandatory |
| D | Admin and employee connection UI plus health/status | Separate request, attestation, consent-needed, active, degraded, disconnected states; no optimistic connected state; retry and reauthorization actions are explicit |
| E | Authorized synthetic end-to-end staging; then separate live test tenant gate | Owner intent → admin review → activation → delta → revision → owner review → authorized answer; denial after consent loss, edit or delete; restart and lease recovery; no customer data |

Gate A is independent of the production OAuth SDK or AWS account. Gates B–C must not bypass activation policy. Gate E requires prior approval for any real tenant credentials/network operations. Local CI should retain all existing tests and use disposable DB/provider fixtures, not live model calls. No production migrations, spend, credentials, commit or push are implied by this document.

## Decision and implementation status

D4: user selected A, deployment-owned integrated broker. Gate A code and migration 0033 were merged in PR #69 after all nine CI checks passed. Gate B (migration 0034) merged in PR #70 after all nine checks passed. Gate C.1 merged in PR #71 after all nine checks passed, including the staging read-grant correction. Gate C.2 merged in PR #72 after all nine checks passed. Gate C.3.1 (migration 0035) merged in PR #73 after all nine CI checks passed. Gate C.3.2 adds leased SDK cache renewal and generation-fenced rotation (migration 0036); acceptance pending. Public callback, vault lifecycle cleanup, selected-resource verification and deployment wiring remain pending. Actual resource scopes and SDK compatibility require provider acceptance in an approved tenant.

References: [Graph delegated access](https://learn.microsoft.com/graph/auth-v2-user), [MSAL authentication flows](https://learn.microsoft.com/en-us/entra/identity-platform/msal-authentication-flows), [selected permissions](https://learn.microsoft.com/en-us/graph/permissions-selected-overview). Provider permissions and consent decisions must be independently validated before deployment.
