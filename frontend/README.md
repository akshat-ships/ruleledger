# Frontend (superseded)

> **Superseded by [`web/`](../web/).** This dependency-free prototype is kept only because its contract tests
> (`service.test.mjs`) check the API shapes it used. It is not the product interface, is not deployed, and gets no
> new features.

First dependency-free product interface, with synthetic demo and optional same-origin API mode. From the repository root run `python3 -m http.server 8765 --bind 127.0.0.1 --directory frontend`, then open `http://127.0.0.1:8765`. The synthetic demo contains fictional policy fixtures and in-memory review simulations, not real model results. It does not publish actual rules or persist customer data. Reload resets the demo. The temporal fixture represents selected dates, not full production bitemporal behavior.

For an approved staging setup, serve these files and the existing Ruleledger `/v1/` routes from the same HTTPS origin. Workspace settings accepts an approved short-lived access token in memory only (no browser storage); no real SSO flow is implemented. Never use real customer data in this prototype. Backend remains authoritative for all permissions and writes. Deployment must enforce TLS, CSP/frame protections, request limits and SSO/session controls. No external deployment or live credentials are configured.

Run `node --check frontend/app.mjs` and `node --test frontend/service.test.mjs` for offline contract checks.
