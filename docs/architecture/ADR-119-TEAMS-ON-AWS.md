# ADR-119: The Teams bot on the AWS deployment

Status: accepted (M46, 2026-12-17)

## Context

The Teams bot (chat answers, Send to Ruleledger, meeting transcripts) worked only in tests. No AWS entry point built
it, and the network ruled it out: the load balancer is internal or open to at most ten listed IP ranges (ADR-111),
and the workers have no internet path. Microsoft's Bot Connector calls the bot from Azure addresses that can't be
listed, and the bot must call back to Teams, Entra and Graph.

## Decision

- **Off by default.** `features.teams` in the staging config turns it on. The bot's client secret is asked for
  without echo and written only to the API's and the answer worker's runtime secrets; the Terraform variables get
  `enable_teams: true` and no secret.
- **One open path.** In a public window with Teams on, the load balancer's security group accepts HTTPS from
  anywhere, and its listener rules do the gating. `POST /teams/messages` goes to the API from any source. Every
  other path, the web app included, is forwarded only from a listed range: one rule per range and path group, since
  a rule holds at most five condition values. Anything else gets a 403. The endpoint's own checks stay the defence:
  a Bot Framework token for our app, our tenant only, a listed Bot Connector host, then a linked person.
- **One worker gets out.** The answer worker joins a `teams_egress` group (HTTPS anywhere through the window's NAT
  gateway) to send replies and read meeting transcripts. The ingestion worker stays endpoint-only. Without Teams,
  nothing changes.
- The API builds the bot binding from its secret. The answer worker gets the bot client, answer detail (`link`
  unless set to `full`), the app URL and, if `features.teams_meetings`, the meeting reader.

## Consequences

- With Teams on, the load balancer is reachable from the internet. Outside the listed ranges it answers only the
  bot endpoint (which rejects anything without a valid token) and 403 for everything else. This replaces the
  "listed ranges only" rule of ADR-111 for Teams windows.
- The answer worker, which handles question text and answers, can then reach any HTTPS host. Outbound traffic
  can't be narrowed to Microsoft hosts with security groups alone. A proxy or firewall with a host allowlist is
  the stronger option if a client requires it.
- Approval cards and change notifications still need the governance lane, which the AWS deployment doesn't run.
- Validated by `terraform validate` and `terraform test` in CI, and by unit tests of the secrets and the entry points;
  not yet run against a real tenant.
