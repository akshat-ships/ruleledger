# Ruleledger design: the Switch identity

Ruleledger lives next to Outlook and Teams, so it borrows their habits (a coloured app bar with search in the middle,
an icon rail on the left, white cards with soft shadows, 8 px corners) and keeps its own colours and one idea: the
switch. The logo is a rule's track changing course: the faded track is the rule that was replaced and stops; the
orange point is the rule in force today. The same drawing shows a rule's history wherever the app shows one.

## Colour (tailwind.config.ts is the only place colours are defined)

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `brand` | #0e2a47 | #0b1626 | The app bar |
| `accent` (harbour navy) | #0e2a47 | #9dbce6 | Primary actions, links, the current rule, selection, focus |
| `signal` (orange) | #e8573a | #f0714f | Only what changed, the logo's point, counts that need attention. Never text on its own colour |
| `canvas` / `surface` | #f4f6f9 / #ffffff | #0f1724 / #172234 | Page / cards, panels, fields |
| `ink` / `muted` | #172033 / #5a667a | #e6ebf2 / #9aa7b8 | Text / supporting text |
| `hairline` / `fill` / `rule` | #e1e6ed / #eef1f5 / #e8ecf2 | #2a374b / #1f2b3f / #243246 | Borders, quiet fills, dividers |
| `correction` | #b42318 | #f2897e | Struck-out (retired, superseded) rules and errors only |
| `pending` | #5b3fa8 | #b9a5ef | Waiting for someone |
| `ok` | #1e6b45 | #7fd0a5 | Approved, done |

A build check fails if a hex colour appears anywhere else under `web/`. Dark mode is a class on `<html>`, set before
paint from the person's choice (System, Light or Dark, in the account menu), stored in this browser only.

## Type

Figtree for everything (self-hosted through `@fontsource`, no calls to Google), with Segoe UI as the fallback.
Page titles 24–28 px bold; rule text 19 on 30; interface 14 on 20; tables 13. Figures use tabular numbers
(`font-mono` is an alias that only switches them on). Sentence case everywhere; no all-caps labels.

## Shape and structure

- The app bar is 48 px, navy, with the mark and name on the left, "Ask a question about your rules" in the middle
  (it sends the question to Ask), and the account menu on the right.
- The rail is 76 px: icon over a short label, a 3 px navy bar marks the current page. Administration sits at the
  bottom. Phones get a menu button in the app bar instead.
- Cards are white with a soft shadow (`shadow-card`) in light mode and a hairline border in dark mode; menus and
  toasts use `shadow-float`. Status tags are rounded: current (navy tint), changed (orange tint), waiting (purple),
  approved (green), retired (struck through).
- The switch drawing appears where a rule's history is shown (Ask: "How this rule changed"). It is the one
  decorative device.

## Words

Plain, active, specific: "Send for review", "No approved rule covers this yet." Errors say what happened and what to
do. Buttons keep the same verb through the flow.

## Screens without the app shell

Sign-in (`/signin`) and client approval (`/approve`) show only the wordmark and one card: no app bar, because the
person has no session (or no account). Both say plainly what went wrong when something does.

## Checking the whole interface

`SWEEP=1 npx playwright test e2e/sweep.spec.ts` screenshots every page and tab in both themes at desktop and phone
width into `/tmp/sweep` and runs axe (WCAG 2.1 AA); findings go to `findings-*.json`. `LIVE_URL=… npx playwright test
e2e/live.spec.ts --project=desktop` does the same against a running API instead of the mock.
