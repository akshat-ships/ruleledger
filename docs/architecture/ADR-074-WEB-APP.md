# ADR-074 — Web app: Next.js shell, server-side API proxy, Ask and Changes

The web app (`web/`) is the product's main interface; it replaces the static `frontend/` pages screen by screen during M7 (the Microsoft consent callback stays there until its page is ported).

**Design.** DESIGN.md from the legacy MVP (light, single rose accent, Hanken Grotesk + Inter + JetBrains Mono), kept because no other direction was chosen. Fonts are bundled with `@fontsource`, so builds need no network and users' browsers never call Google. A token check fails on any hex colour outside `tailwind.config.ts`.

**Security model.**
- The browser never holds an API token and never calls the API. `/api/rl/[...path]` is a server-side proxy that attaches the signed-in user's access token, allows only `/v1/workspaces/<configured workspace>/...` paths (no dot segments, encoded separators or control characters), JSON bodies up to 1 MB, a filtered query string, and refuses cross-site writes by checking `Origin`. Upstream redirects are not followed; responses are `no-store`.
- Sign-in: Microsoft Entra ID through Auth.js (next-auth v4) with PKCE and state; the access and refresh tokens live in the encrypted session cookie, are refreshed server-side, and are never copied into the session the browser can read.
- A fixed development token exists for local work and the smoke tests; the app throws if it is set in production.
- Pages require a session (middleware); API routes answer 401 themselves rather than redirecting.
- Headers: a strict Content-Security-Policy (`default-src 'self'`, `frame-ancestors 'none'`, no third-party origins), `nosniff`, no referrer, HSTS in production.
- Roles come from the API (`GET /me`), not from browser storage; they only choose which pages appear, and the API still enforces every call.

**Screens in this step.** Ask (question, as-of date, polling, cited answer with rose citations that select their source card, the current-vs-older card, the calculator's decision and working, the not-covered card with an expert hand-off that requires consent worded to say the process owner will see the question) and Changes (feed with the old wording struck through, high-risk marking, acknowledgement, owners' "who has seen this", following and notification settings with a warning when no contact is on file). `GET /notification-preferences` was added so the settings show their real state.

**Types.** Generated from `docs/api/openapi.json` with `openapi-typescript`; card and change shapes, which the API returns as open objects, are typed by hand from the backend modules.

**Testing.** Playwright smoke tests against a synthetic API that rejects requests without the proxy's bearer token, at 1440px and 390px: answers and citations, calculations, the expert hand-off, changes and settings, proxy refusals (other workspaces, dot segments, cross-site writes, non-JSON bodies never reach the API), security headers and no horizontal scrolling. A CI job runs the token check, API-type check, type check, lint, production build and the smoke tests.

Not included yet: Review, Sources, Capture, Setup, Entities and Admin screens (next steps), answer history, the invoice picker, and the passage drawer with the original document.

**Known backend follow-up.** The API currently requires access tokens with `typ: at+jwt`; Microsoft Entra issues `typ: JWT`. Accepting Entra's tokens safely (issuer, audience, `tid`, signing keys from the tenant's JWKS) belongs to M8 enterprise identity; until then the app works against an identity provider that issues RFC 9068 tokens, or with the development token.
