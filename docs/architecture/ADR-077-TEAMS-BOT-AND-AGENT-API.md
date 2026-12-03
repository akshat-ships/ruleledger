# ADR-077 — Teams bot and agent API (MCP)

Completes the M7 interfaces from the product plan: a Teams bot (private Q&A with answer cards, feedback,
"ask an expert", change notifications) and a read-only agent API for customers' own Copilot or agents.
Both reuse the existing permission-checked reads and answer jobs; neither adds a way to change knowledge.

## Agent API

A dual-era MCP server per workspace (`docs/api/AGENT_API.md`). Modern requests (`2026-07-28`) are served
statelessly and rejected with `-32020 HeaderMismatch` when `MCP-Protocol-Version`, `Mcp-Method` or `Mcp-Name`
disagree with the body (including a legacy header with modern `_meta`); unsupported versions get `-32022` with
the supported list. Legacy clients (`2025-11-25`, `2025-06-18`) get `initialize` without sessions. Tools are
read-only (`readOnlyHint`), use the caller's own token and the same `search_claims`, `read_claim` and
`change_feed` as the API, so they cannot see more than the web app. Failures return a generic error and never
echo the question. Off unless enabled; browser origins must be allowed explicitly; rate-limited per person.
MCP and the Teams endpoint are not in `openapi.json` because they follow their own protocols.

## Teams bot

**Who is asking.** Every activity must carry a Bot Connector JWT: RS256, issuer `https://api.botframework.com`,
audience our bot app ID, 5 minutes of clock skew, a signing key from `login.botframework.com` endorsed for
`msteams` (403 otherwise), and a `serviceurl` claim equal to the activity's. Keys are fetched from Microsoft's
fixed metadata URL, refreshed at least daily and on an unknown key at most every 5 minutes; this is the one
place Ruleledger discovers keys over the network. Only one-to-one chats from the configured tenant, with a
`serviceUrl` on the allow-list, are accepted. The sender's Entra object ID maps to a person through an
ordinary identity binding under the issuer `urn:ruleledger:teams:<tenant>`, so all existing permission checks
apply unchanged. Creating that binding is an audited administrator command (`ruleledger.admin link-teams`),
not a workspace-owner setting: an owner who could link any Teams account could act as anyone. An unlinked
account learns only that it is not linked.

**Answers.** A message becomes an ordinary answer job for that identity (request key `teams:<activity id>` and
the activity's own timestamp, so Bot Framework retries map to the same job), plus a reply target in
`teams_replies`, both under the answer role and the same organization and request-identity row security as
`answer_jobs`. The API replies at once only with a typing indicator or a short text (help, not linked, too
many questions). The answer card is sent by a new `teams` worker stage in the answer lane: it re-reads the
answer with `get_result` under the asker's identity, so Teams gets exactly what the web app would show then;
if access or the rules changed it says the answer is no longer available. Delivery is at-least-once with
leases and exponential backoff (5 attempts), and replies older than an hour are not sent.

**Rule text in chat is a deployment choice.** Notifications never carry rule text (ADR-071). An answer card
does, because the person asked for it, but Teams chat history outlives later access changes. Deployments set
`teams_answer_detail` to `full` (answer, sources, older versions labelled as no longer current, calculation
working) or `link` (only "your answer is ready" and a link). There is no default.

**Feedback and experts.** Cards carry "Helpful"/"Not right" (new `answer_feedback` table, one row per answer,
the asker's latest choice; also available in the web app and through `POST …/answers/{job}/feedback`) and, for
uncovered questions, an expert picker with a consent toggle that is off until the person switches it on; the
existing `escalate_question` does the rest. Expert replies still go to the owner and through review (hard rule 13).

**Notifications.** The existing `TeamsActivitySender` sends `ruleChanged` activity-feed notifications. The app
package (`integrations/teams/`) now declares that type with the template `{topic}`, and a test ties the two
together. Manifest schema 1.25, personal scope only.

## Not done

- Not yet run against a real tenant (the M7 gate). Setup steps are in `integrations/teams/README.md`.
- No natural-language "as of" in Teams; questions are answered for now (use the web app or `as_of` in MCP).
- The AWS runtime does not yet build the Teams binding or notification senders; that belongs to the AWS deployment work.
- The API still requires `typ: at+jwt` access tokens; Entra issues `JWT` (M8).
- The MCP rate limit is per API instance, not shared.
