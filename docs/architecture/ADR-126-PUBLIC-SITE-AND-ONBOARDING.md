# ADR-126: Public site, access requests and operator onboarding

Status: accepted (M56, 2026-12-18)

## Context

Ruleledger needs a face (#64): a homepage, a way for companies to ask for access, approval by us, and a guided
path to a working deployment. A deployment serves exactly one company: its organisation, Microsoft tenant and first
owner come from the `tenant` block of the deployment secret (ADR-111), and the API reads the organisation from an
environment variable. So self-serve sign-up inside the product isn't possible without making the backend
multi-tenant, which is a much larger change and not what early customers need.

## Decision

- A separate app in `site/` (Next.js, same stack and design tokens as `web/`), hosted on Vercel at nekora.app, with
  its own small Postgres database (Neon). It never holds customer documents, rules or Microsoft data.
- The homepage only describes what is built. The request form collects what we need to judge fit, records the
  privacy notice version agreed to, rate-limits by a keyed hash of the network address (never the address itself),
  allows one request per email per day, and drops bots with a honeypot. Repeats and drops look the same as a success
  to the sender.
- The console is for Rule Ledger operators: email and password checked against scrypt hashes in the
  `CONSOLE_OPERATORS` setting (hashed from a hidden prompt), a 12-hour HMAC-signed, HttpOnly, SameSite=Strict cookie
  scoped to `/console`, same-origin checks on every write, and sign-in lockout after 8 failures in 15 minutes. Every
  decision and onboarding change is audited.
- Approving starts onboarding: seven steps in order (fit call, our entity registered, agreements signed, tenant
  details, deployment created, Microsoft admin consent, first owner set up). Tenant details are validated exactly as
  `tenant_setup.validate` does, and the console shows the tenant block to paste into the deployment secret.
- Declining needs an internal note. Declined requests are deleted 180 days after the decision.
- The site sends no email. Operators reply from their own mailbox, with templates.

## Consequences

- Creating a deployment is still an operator task (ops scripts and the tenant block). The console tells the
  operator what to do and records that it was done; it doesn't do it.
- The privacy notice names Rule Ledger as responsible for the form's data, which requires the entity to exist. Have it
  and the agreements reviewed by an Indian lawyer before the site goes live (#65).
- Operators aren't notified of new requests; they check the console.
