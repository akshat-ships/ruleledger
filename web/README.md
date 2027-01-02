# Ruleledger web app

Next.js 16 (App Router), React 19, TypeScript and Tailwind, built to DESIGN.md (light and dark, harbour navy with an orange signal colour, Figtree; the font is bundled, nothing is loaded from Google).

- The browser talks only to this app. `/api/rl/...` is a server-side proxy to the Ruleledger API that attaches the signed-in user's access token, accepts only the configured workspace's `/v1/workspaces/<id>/...` paths, JSON bodies and same-origin writes.
- Sign-in is Microsoft Entra ID through Auth.js (next-auth v4, PKCE). Tokens stay in the encrypted session cookie and are never sent to the browser.
- API types are generated from `../docs/api/openapi.json` (`npm run api:types`); `npm run check:api` fails when they are stale.
- `npm run check:tokens` fails when a hex colour appears outside `tailwind.config.ts`.

Local development without an identity provider: copy `.env.example` to `.env.local`, point `RULELEDGER_API_URL` at a local API and set `RULELEDGER_DEV_TOKEN` (refused when `NODE_ENV=production`).

Smoke tests: `npm run test:e2e` starts a synthetic API (`e2e/mock-api.mjs`) and the app, then drives Chrome at 1440px and 390px. Set `CHROME_PATH` to use a locally installed Chrome instead of Playwright's browser. `SCREENSHOTS=1 npx playwright test e2e/screens.spec.ts` writes review screenshots to `/tmp/shots`.
