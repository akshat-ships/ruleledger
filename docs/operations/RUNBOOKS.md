# Runbooks

What to do when an alarm fires or someone reports a problem. Commands assume the administrator environment
(`RULELEDGER_ADMIN_DATABASE_URL`, `RULELEDGER_ORGANIZATION_ID`) and read-only access to the logs. Never paste
customer content (questions, rule text, documents) into tickets or chat; use job ids, source ids and request ids.

Start every incident with `python -m ruleledger.admin ops-status`: it shows every queue at once.

## R1 — API not ready or returning errors

1. `GET /health/ready`. 503 means the read role cannot connect or row security is not enforced.
2. Database reachable? Check RDS status, connections, CPU (R8). A rotated database password not yet in the
   secret store also gives 503.
3. Errors on one route: filter `http.request` by `route` and `status`; take a `request_id` from a user report to find
   their request. Logs carry the error class only; reproduce with synthetic data, never with the user's content.
4. Started after a deployment: roll back to the previous task definition, then investigate.
5. Many 401s: identity configuration (issuer, audience, tenant keys); see IDENTITY_SETUP.md.

## R2 — Answers waiting too long

1. `ops-status`: `answers_queued` high and `answers_running` at the worker count means not enough workers;
   `answers_running` 0 means workers are not answering (go to R3).
2. Scale answer workers. Each handles one question at a time; capacity per worker ≈ 60 ÷ (4 × model call time)
   answers a minute (DRILLS.md). The organization ceiling is the budget's calls per minute ÷ 4.
3. Model latency up? Check the provider status and the generate/verify stage durations.
4. One person cannot ask more: they have 20 questions outstanding (HTTP 429). Expected; they wait or cancel.

## R3 — Worker stage failing or worker gone

1. Find the stage and error class in `worker.stage_failed`. A stage backs off up to 60 s and keeps retrying; other
   stages keep working.
2. `OperationalError`/`InterfaceError`: database (R8). `BudgetDenied`: R4. `AccessDenied`/`ClientError` on the
   model: provider credentials or quota.
3. Worker crashed or was killed: its in-flight question is picked up by another worker within 90 s (drilled). Graceful
   stops (SIGTERM) finish the current step. Make sure at least one worker per lane is running.
4. No metric lines at all: the worker is not running, or its log group is not receiving; check the service's tasks.

## R4 — Model budget or uncertain model calls

1. `budget_used_ratio` near 1: answering and extraction stop when the budget is spent (requests are refused, not
   overrun). Decide with the customer whether to raise `inference_budgets.monthly_limit`; record the decision.
2. A sudden rise: compare `model_calls_1h` with `answers_1h` (about 4 calls per answer) and the extraction backlog
   (a large import costs one call per document); a loop shows as many calls per answer.
3. `model_calls_uncertain_1h`: the provider call timed out or its usage could not be confirmed. Check the provider
   status; the ledger keeps the reservation so spend is not under-counted.

## R5 — Index backlog

`index_backlog` above 0 for long means published rules have no embedding, so vector search and the disagreement
scan miss them (answers still work through keyword search). The answer lane's `index` stage embeds 10 versions per
pass. Check `worker.stage_failed` with `stage=index`; usually the embedding route or budget (R4).

## R6 — Documents not being processed

1. `ingestion_failed` or `extraction_failed` rising: one bad file fails alone; many means a parser or the
   extraction model. Find the stage in `worker.stage_failed` (`parse`, `discover`, `extract`).
2. Backlog rising with no failures: the ingestion lane is not running or is starved; scale it.
3. Extraction leases are 5 minutes, so a crashed extraction worker delays one document by up to 5 minutes.
4. Uploads stuck in quarantine: the screening service (separate role, not in `ops-status`).

## R7 — Notifications or Teams replies not delivered

1. Notifications are sent only if a channel is configured; otherwise they stay in the app (not an incident).
2. `teams_replies_failed_1h`: Bot Framework credentials or the service URL (a reply fails after 5 attempts). Access is
   re-checked before sending: someone who lost access gets an "unavailable" message instead of the answer, recorded as
   sent, not failed.

## R8 — Database

CPU, storage, connections: the API opens a connection per request. With several API tasks, add RDS Proxy or
PgBouncer before raising `max_connections`. Storage: retention (`apply-retention`) and the audit export keep growth
in check; never delete audit rows. Restore: follow DRILLS.md (restore to a new instance, run the checks, then switch).

## R9 — "I can see something I should not" / "I cannot see something I should"

Treat the first as a possible security incident (R10) until shown otherwise.

1. Get the person, the workspace, the rule or source, and the time. Not the content.
2. Check grants and membership: does the person have an active membership, an active identity link, and a current
   grant to **every** evidence revision of the rule? Access needs all of them (ACCESS_MATRIX.md).
3. Seeing too much: if the matrix says they should not, revoke now, then R10. Stored answers re-check access when read.
4. Seeing too little: usually a missing grant on one evidence revision, an expired grant, or SCIM deprovisioning.

## R10 — Security incident

1. Contain first. To cut one person off now: `python -m ruleledger.admin suspend-person --principal <id> --by <you>
   --reason "..." --reference <incident>`. It turns off the person, every identity link (sign-in, Teams, agent API) and
   every membership in one step; access ends on every path (ACCESS_MATRIX.md) and an Entra sync cannot undo it. Also
   deactivate them in Entra if the account itself is compromised. `lift-suspension` restores exactly what was active
   before (unless Entra has since deactivated them). To cut a group off: `unmap-group`. Revoke source grants as needed.
   Rotate the affected secret (SCIM bearer, bot secret, database role password).
2. Preserve evidence: `export-audit` for the window, keep the logs, note request ids. Do not delete anything.
3. Notify the customer within the contractual window (DPA: 48 hours, template) with what is known.
4. Erasure requests that arise are handled by `purge-source` / `erase-person` (DATA_RETENTION.md), two owners.

## R11 — A dependency vulnerability is reported

The weekly *Security checks* run fails on a new advisory. Follow the triage rules in SECURITY_PACK.md: upgrade, or
record why it does not apply. Dependabot opens the update PR; it must pass CI and the drills before merging.
