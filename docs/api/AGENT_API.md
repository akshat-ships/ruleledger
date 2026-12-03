# Agent API (MCP)

Lets a customer's own Copilot or agent read the approved rules a person may see. Read-only: it never
writes, never generates an answer, and returns rule statements with source locators (not passage text).

- **Endpoint:** `POST https://<api>/v1/workspaces/<workspace>/mcp` (Streamable HTTP, JSON responses only).
- **Auth:** the person's own bearer token, the same as for the web app; agents see what that person sees.
  Unauthenticated requests get `401` with `WWW-Authenticate: Bearer resource_metadata="…"`, pointing at
  OAuth protected-resource metadata (RFC 9728) when `RULELEDGER_PUBLIC_URL` is set.
- **Versions:** MCP `2026-07-28` (stateless, `server/discover`, `Mcp-Method`/`Mcp-Name` headers checked against
  the body) and the earlier `2025-11-25` / `2025-06-18` clients that start with `initialize`. No sessions.
- **Enable:** `RULELEDGER_ENABLE_AGENT_API=true`. Browser-based clients also need their origin in
  `RULELEDGER_AGENT_ALLOWED_ORIGINS` (JSON list); requests from other origins get `403`.
- **Limits:** 120 tool calls per person per minute per API instance.

| Tool | Arguments | Returns |
| --- | --- | --- |
| `search_rules` | `question`, optional `as_of` (date or date-time with zone), `context` (e.g. `{"client": "Northwind"}`), `limit` (1–10) | matching approved rules in force on that date, each with `claim_id`, statement, effective dates, scope and sources |
| `get_rule` | `claim_id`, optional `as_of`, `context` | the version that applied on that date, or `found: false` |
| `list_rule_changes` | optional `limit` (1–50) | the person's recent rule changes and whether they acknowledged them (needs the governance database) |

A plain date means midday UTC on that date, so a rule effective that day is included in every time zone.
Invalid arguments come back as tool errors (`isError: true`) the agent can correct; unknown tools and
malformed requests are protocol errors.
