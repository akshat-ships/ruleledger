# nekora.app: homepage, request access, operator console

A small Next.js app, separate from the Ruleledger product (`web/`). It holds no customer documents or rules: only
access requests from the form, onboarding progress, and the console's audit trail, in its own Postgres database.

- `/`: the homepage. Every claim on it describes something Ruleledger does today; keep it that way.
- `/request-access`: the form. Saves to `access_requests`; one request per email per day; at most five per network
  address per hour; a hidden honeypot field drops bots.
- `/privacy`: the notice the form links to. Keep it in step with what the code does; bump `PRIVACY_VERSION` in
  `lib/validate.ts` when it changes, so each request records the version its sender agreed to.
- `/console`: for Rule Ledger operators only. Approve or decline requests, then work through onboarding. The
  onboarding produces the exact `tenant` block that `backend/src/ruleledger/tenant_setup.py` accepts.

## First-time setup (about 20 minutes)

1. **Database.** Create a free Neon project (region: Singapore or Mumbai if offered). Copy its connection string.
2. **Tables.** On your Mac, from `site/`: `npm ci`, then `DATABASE_URL='<connection string>' npm run db:migrate`.
   Running it again later is harmless.
3. **Your operator login.** `npm run make-operator -- you@yourcompany.com`. It asks for a password twice without
   showing it and prints one line, `you@...=scrypt$...`. That line is safe to paste into Vercel; the password isn't
   in it.
4. **Vercel project.** New project from the GitHub repo, **Root Directory: `site`**. Environment variables
   (Production):
   - `DATABASE_URL`: the Neon connection string
   - `SESSION_SECRET`: `openssl rand -base64 48`
   - `CONSOLE_OPERATORS`: the line from step 3 (comma-separate several operators)
   - `NEXT_PUBLIC_CONTACT_EMAIL`: the address shown in the footer and privacy notice
   - `SITE_URL`: `https://nekora.app`
   - `NEW_REQUEST_WEBHOOK_URL` (optional): an incoming webhook that takes `{"text": "..."}`, such as a Slack
     incoming webhook. Each new request pings it with the company, its size and suite, and a console link; never the
     person's name, email or message.
5. **Domain.** In Vercel, Domains: add `nekora.app` and follow its DNS instructions at your registrar.
6. **Check.** Open `/request-access`, send a test request, sign in at `/console`, decline it with a note.

## Day to day

- New requests appear at `/console/requests`. With `NEW_REQUEST_WEBHOOK_URL` set you also get a ping in that
  channel for each new one (a repeat from the same person within a day doesn't ping). The site sends no email.
- Declining needs a note for the record (they never see it). Declined requests are deleted 180 days after the
  decision, as the privacy notice says.
- The reply templates under each decision open in your own email; the site sends nothing.
- To add an operator: hash their password (step 3) and append the line to `CONSOLE_OPERATORS`. To remove one, delete
  their entry; their sessions stop working at once.

## Checks

`npm run lint`, `npm run typecheck`, `npm run check:tokens`, `npm run test:unit`, and `npm run test:e2e` (needs a
local Postgres in `SITE_TEST_DATABASE_URL`). CI runs all of them in the `site` job.
