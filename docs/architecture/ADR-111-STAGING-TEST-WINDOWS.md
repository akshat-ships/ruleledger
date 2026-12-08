# ADR-111 — Staging as time-limited test windows, deployed by GitHub with your approval

M35.

**Context.** AWS staging was deployable (ADR-109, ADR-110) but only by hand, and checking the path to a first live
test found five things that would have stopped it: nobody outside AWS could reach the private load balancer; the
migration task read a copy of the RDS administrator password, which RDS rotates every seven days; current Claude
models on Bedrock are served only through inference profiles, which the worker policy and IAM refused, and they do
not support `CountTokens`, which the gateway called before every request; a fresh database had no organization or
owner, so nobody could sign in; and there was no Terraform state store. The budget is about 24 hours of running
time in total, so staging should exist only while it is being tested.

**Decision.**

- *Windows.* Two workflows: open (approval required, environment `staging`) and close (manual, plus an hourly check
  that closes any window past its `WindowExpiresAt` cluster tag; environment `staging-close`). Both call
  `ops/aws/window.sh`, which also runs from an administrator's machine. Close turns the runtime off, stops the
  database and proves no NAT gateway, interface endpoint, load balancer or task remains.
- *Identity.* GitHub signs in through OIDC to roles that trust only this repository's two environments; no AWS key
  is stored. The deploy role can manage only staging-named roles and pass them only to ECS, and is denied reading
  any secret's value; because it can create task roles it is close to administrator within the account, which is
  acceptable only in the dedicated staging account and behind approval. The close role has the same reach but is
  denied creating anything that costs money and starting any task.
- *Access.* `public_ingress_cidrs` makes the load balancer internet-facing for at most ten listed IPv4 ranges (each
  /24 or narrower; the workflow sends /32s), HTTPS only; empty keeps it internal. The staging name lives in a Route
  53 zone delegated once, so each window points it at the new load balancer, and the certificate validates itself.
- *Web to API.* The web server now calls the API inside the VPC at `api.ruleledger.internal:8000` (Cloud Map),
  reachable only from the web task's security group, instead of through the load balancer: a public load balancer
  has no route back in from the private subnets. Load balancer to task traffic is already plain HTTP inside the VPC,
  so this adds no exposure. This reverses ADR-109's "never directly".
- *Migration.* ECS injects the administrator password from RDS's managed secret at launch. After migrating, the task
  creates the first tenant from the `tenant` block of its secret (organization, workspace, the owner bound to their
  Entra object ID, organization administrator, inference budget, extraction policy) only where missing, never
  changing what exists; then provisions and proves the roles (ADR-110), with real rows to hide.
- *Models.* A worker policy may approve an Anthropic geographic inference profile (`us.`, `eu.`, `apac.`, `jp.`) whose
  geography contains the deployment region; `global.` routes anywhere and is refused. IAM allows the profile and its
  models only through that profile. For profile models the input ceiling is checked by UTF-8 length (a token never
  covers less than a byte, so this cannot undercount) instead of `CountTokens`; reservation and settlement are
  unchanged.
- *Secrets* are created from the administrator's machine by `ops/aws/staging_secrets.py`, which generates every
  password, validates tenant and worker policies with the application's own rules, and outputs only ARNs and
  settings for `STAGING_TFVARS_JSON`. *Smoke test* (`ops/aws/smoke.py`) connects to the load balancer but verifies
  TLS for the staging name.

- *Sign-in egress.* Microsoft sign-in needs the web task (token exchange) and the API (signing keys) to reach
  `login.microsoftonline.com`, which the private subnets could not. A running window therefore has one NAT gateway,
  and the web and API tasks join an `identity_egress` group allowing HTTPS out; screening keeps its own group. The
  workers, which handle document text and model calls, keep endpoint-only egress. Security groups cannot filter by
  name, so web and API can reach any HTTPS host; a domain allow-list needs AWS Network Firewall (about $0.40 an hour),
  a production decision.

**Consequences.** Teams, Slack, inbound email and SCIM cannot reach an IP-locked window. The byte bound reserves
more budget than a token count would; route ceilings for profile models are set to fit the 60 000-character input
limit. Terraform validation and contract tests run only in CI. GitHub's scheduled runs can start late, so a window
may outlive its time by somewhat more than an hour.

**Rejected.** A second, internal load balancer with split DNS for the web-to-API call (more cost and parts). A
tunnel into a private load balancer (Microsoft sign-in redirects across a tunnel). Long-lived AWS keys in GitHub.
Counting tokens through the `bedrock-mantle` endpoint (another endpoint, signing path and IAM resource for a
pre-check the byte bound already makes safe).
