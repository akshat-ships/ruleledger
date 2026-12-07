# Ruleledger design: the Ledger identity

Ruleledger keeps an organisation's rules the way an accountant keeps a ledger: every entry has a date, a source and
a signature, and nothing is erased, only struck through. The interface borrows that book, not a generic dashboard.

## Colour (tailwind.config.ts is the only place colours are defined)

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `canvas` | #f4f7f5 | #0f1513 | Page |
| `surface` | #ffffff | #161e1b | Cards, panels, fields |
| `ink` | #17201c | #e4ece8 | Text |
| `muted` | #4e5e57 | #9cafa6 | Supporting text |
| `hairline` / `rule` | #d7e0db / #e3ebe6 | #2a3631 / #24302b | Borders, ledger ruling |
| `accent` (ledger green) | #1e5b4f | #74c3aa | The one accent: primary actions, current rule, selection, focus |
| `correction` (red ink) | #b3261e | #f2897e | Struck-out rules (retired, superseded) and errors only |
| `pending` | #8a5a00 | #e8b75a | Waiting and high risk |

A build check fails if a hex colour appears anywhere else under `web/`. Dark mode is a class on `<html>`, set before
paint from the person's choice (System, Light or Dark, in the account menu), stored in this browser only.

## Type

- Source Serif 4 for the words that matter: page titles, questions, and every rule statement. A rule always reads as
  an entry in the book, in serif; a superseded one is struck through in correction red.
- Public Sans for the interface, with tabular figures for dates and amounts (`font-mono` maps to it).
- Sentence case everywhere; no all-caps labels.

## Shape and structure

- 6–8px corners (`rounded-md`, `rounded-lg`); no pill buttons. Borders, not shadows; only toasts and menus float.
- Tabs are underlined, not filled. Status tags are small rectangles: `current` (green), `struck` (red), `pending`.
- The answer to a question sits on ruled lines with a green margin: the ledger entry. That is the one decorative
  device; it appears nowhere else.
- Navigation is a labelled sidebar on desktop and a menu on phones.

## Words

Plain, active, specific: "Send for review", "No approved rule covers this yet." Errors say what happened and what to
do. Buttons keep the same verb through the flow.

## Screens without the app shell

Sign-in (`/signin`) and client approval (`/approve`) show only the wordmark and one card: no sidebar, because the
person has no session (or no account). Both say plainly what went wrong when something does.

## Checking the whole interface

`SWEEP=1 npx playwright test e2e/sweep.spec.ts` screenshots every page and tab in both themes at desktop and phone
width into `/tmp/sweep` and runs axe (WCAG 2.1 AA); findings go to `findings-*.json`. `LIVE_URL=… npx playwright test
e2e/live.spec.ts --project=desktop` does the same against a running API instead of the mock.
