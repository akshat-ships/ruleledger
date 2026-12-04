# Monitoring

What Ruleledger reports about itself, what to alarm on, and where each alarm leads. Runbooks are in
[RUNBOOKS.md](RUNBOOKS.md). Nothing here is deployed yet: the AWS runtime (log groups exist in Terraform; metric
filters, alarms and an alert topic do not) is outside the work done so far.

## Signals

**Logs.** The API and every worker write one JSON object per line on stdout (`ruleledger/observability.py`). A line
has `time`, `level`, `logger`, `event`, and only these fields: organization, workspace, request id, method, route
template, status, duration, stage, outcome, error class, lane, attempts, job kind, count. There is no field for free
text, so questions, rule text, file names, tokens and exception messages cannot reach the logs; the error field holds
the exception class only. Enforced by `tests/test_observability.py` and by the load drill, which searches every
process log for question and rule text.

| Event | From | Meaning |
|---|---|---|
| `http.request` | API | One per request: route template (never the path's query string), status, duration, request id (`X-Request-Id`, echoed) |
| `worker.stage_failed` | worker | A stage raised; the stage, error class and consecutive failure count. The stage backs off up to 60 s |
| `worker.metrics_failed` | worker | The snapshot query failed |

The web app polls an answer once a second (for up to 90 s), so each question adds roughly one access line per second
it takes. Budget log storage accordingly; set log retention per the customer contract (DATA_RETENTION.md).

**Metrics.** Every worker writes CloudWatch Embedded Metric Format lines every 60 s (`--metrics-seconds`), namespace
`Ruleledger`. CloudWatch Logs turns them into metrics without extra permissions or agents; elsewhere they are plain JSON.

- Per worker, dimensions `Organization`, `Lane`: `stage_<stage>_<worked|idle|errors>` (counts since the last line; use Sum).
- Per organization, dimension `Organization`, from the database (`persistence/ops_metrics.py`; also
  `python -m ruleledger.admin ops-status`). Every worker writes it, so use Maximum, not Sum:

| Metric | What it is |
|---|---|
| `answers_queued`, `answers_running` | Questions waiting, and being answered |
| `answers_oldest_queued_seconds` | How long the oldest waiting question has waited |
| `answers_1h`, `answers_retried_1h`, `answers_failed_1h`, `answers_needs_review_1h` | Questions in the last hour; retried after a lost lease; failed; sent to an expert |
| `ingestion_backlog`, `ingestion_failed`, `extraction_backlog`, `extraction_failed` | Documents waiting or failed in parsing and extraction |
| `index_backlog` | Published rule versions without an embedding (vector search and the disagreement scan miss them) |
| `notifications_pending`, `notifications_oldest_pending_seconds` | Change notifications not yet delivered |
| `teams_replies_pending`, `teams_replies_failed_1h` | Teams answers waiting or failed |
| `model_calls_1h`, `model_calls_uncertain_1h` | Model calls; calls whose outcome or cost could not be confirmed |
| `budget_used_ratio` | Share of the monthly model budget spent |

Upload screening runs under its own database role and is not in the snapshot.

**Health.** `GET /health/live` (process up) and `GET /health/ready` (the read role connects and row security is
enforced; 503 with no detail otherwise). Point the load balancer's health check at `/health/ready`.

## Alarms

Starting thresholds for a pilot; tune them from real traffic. Each names its runbook.

| Alarm | Condition | Severity | Runbook |
|---|---|---|---|
| API not ready | load balancer unhealthy hosts > 0 for 2 min | page | R1 |
| API errors | `http.request` with status ≥ 500 > 5 in 5 min | page | R1 |
| Answers waiting | `answers_oldest_queued_seconds` > 120 for 5 min | page | R2 |
| Answers failing | `answers_failed_1h` > 5, or `answers_retried_1h` > 10 | ticket | R2, R3 |
| Worker stage failing | `stage_*_errors` Sum > 0 for 3 consecutive minutes on one stage | ticket | R3 |
| No metrics | no snapshot for 5 min (missing data treated as breaching) | page | R3 |
| Model budget | `budget_used_ratio` > 0.8 | ticket; > 0.95 page | R4 |
| Model uncertainty | `model_calls_uncertain_1h` > 10 | ticket | R4 |
| Index backlog | `index_backlog` > 0 for 30 min | ticket | R5 |
| Ingestion stuck | `ingestion_backlog` or `extraction_backlog` rising for 30 min, or `*_failed` increasing | ticket | R6 |
| Notifications stuck | `notifications_oldest_pending_seconds` > 3600 | ticket | R7 |
| Teams replies failing | `teams_replies_failed_1h` > 3 | ticket | R7 |
| Database | RDS CPU > 80% 15 min, free storage < 20%, connections > 80% of max | ticket | R8 |

Alert routing (who is paged, how) is the customer's or operator's on-call setup; nothing is configured.
