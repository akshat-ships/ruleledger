# Load, crash and recovery drills

Three drills run against a **real local stack**: a scratch PostgreSQL database, the API under uvicorn and worker
processes, each connecting with its own least-privilege role exactly as in synthetic staging. Models are the
evaluation's scripted models with a configurable delay per call standing in for provider latency. Code in
`ops/drills`; CI workflow *Drills* runs them weekly, on demand and on changes to workers, job queues or migrations.

```
PYTHONPATH=ops/drills:evaluation:backend/src python -m ruleledger_drills load   --admin-url postgresql://…/postgres
PYTHONPATH=ops/drills:evaluation:backend/src python -m ruleledger_drills crash  --admin-url postgresql://…/postgres
PYTHONPATH=ops/drills:evaluation:backend/src python -m ruleledger_drills backup --admin-url postgresql://…/postgres
```

The admin URL must point at a scratch cluster: the drills drop and create databases named `ruleledger_drill*` and
create the `rl_staging_*` roles. Each writes `drill-<name>.json` and exits 1 if a check fails.
The backup drill needs `pg_dump`/`pg_restore` of the server's major version; set
`RULELEDGER_DRILL_PG_EXEC="docker exec -i <container>"` to use the database container's own tools (CI does this).

## What each drill checks

| Drill | Gated (fails the run) | Recorded only |
|---|---|---|
| load: many people asking while the ingestion worker parses and extracts documents | every answer correct; no HTTP errors; nothing left unfinished | latency p50/p95/p99, answers per minute, peak database connections, ingestion progress |
| crash: graceful stop (SIGTERM, as ECS sends) then a hard kill mid-answer | nothing left running after a graceful stop; every question answered exactly once and correctly | time to finish others, time to recover the killed question, attempts |
| backup: dump during traffic, restore to a new database, then serve from it | row security policies and role grants restored; answers given before the dump identical; audit trail identical and hash chain verifies; a correct answer from the restored copy | dump and restore time, size, questions asked after the dump started (lost) |

## Results (2026-12-03, 2-vCPU container, PostgreSQL 16 on the same machine)

Load, 60 s or 40 s runs, simulated model latency 0.2 s per call (four calls per answer):

| People asking | Answer workers | Answers / min | p50 | p95 | Correct |
|---|---|---|---|---|---|
| 5 | 2 | 118 | 2.6 s | 3.1 s | 100% |
| 20 | 1 | 48 | 23.3 s | 26.3 s | 100% |
| 20 | 2 | 86–88 | 13.1–13.8 s | 14.7–15.2 s | 100% |
| 20 | 4 | 156 | 7.4 s | 8.7 s | 100% |
| 20 | 8 | 288 | 3.9 s | 5.9 s | 100% |

Each run also parsed and extracted 20–40 documents at the same time; peak database connections stayed at or below 24.

Crash (simulated model latency 1 s): graceful stop took 4 s and left nothing running. After a hard kill, the other
questions finished within 41 s. The question in flight was recovered after **304 s** with the original 5-minute
lease, and after **94 s** once the lease was shortened to 90 s and renewed before every model call (fixed in this
milestone). All 12 questions were answered once and correctly in both runs.

Backup: a 0.5 MB database dumped in 0.2 s, restored in 0.7 s, and served a correct answer 2.9 s after the restored
stack started. 18 questions asked after the dump started were not in it — that is the data-loss window of any
point-in-time backup.

## What the numbers mean, and what they don't

- **Latency under load is queueing, not slowness.** A worker answers one question at a time; throughput grows almost
  linearly with workers because they mostly wait on the model. Answers per minute per worker ≈ 60 ÷ (4 × model call
  time + about 0.3 s). Real provider latency has not been measured (no live runs yet); for example, if each call took
  1.5 s, one worker would give about 9 answers a minute. Size the answer workers from measured staging latency.
- **Hard limits.** The inference budget allows at most 10,000 model calls a minute per organization, so at most
  about 2,500 answers a minute whatever the worker count. Each person may have 20 questions outstanding.
- **Connections.** The API opens a database connection per request. At 24 peak connections this was fine; with
  several API tasks, put a connection pooler (RDS Proxy or PgBouncer) in front of the database.
- **The machine is small and shared.** On 2 vCPUs the polling clients, the API, workers and PostgreSQL compete, so
  the figures are relative, not production capacity. They are recorded in CI to spot regressions, not gated.
- **Backup size.** A tiny database restores in under a second; restore time grows with data. The drill proves the
  procedure and the integrity checks, not a production RTO.

## Other job leases

| Queue | Lease | Recovery after a crashed worker |
|---|---|---|
| Answers | 90 s, renewed before each model call | ≤ 90 s (drilled) |
| Parsing | 60 s, renewed every 20 s while the parse runs, up to 2 min + 1 min per MiB (at most 15 min) | ≤ 60 s; a slow parse is not retried (drilled, below) |
| Upload screening | 60 s | ≤ 60 s (not drilled) |
| Extraction | 5 min | ≤ 5 min; background work nobody waits on interactively |
| Connector sync | 10 min | ≤ 10 min; background |

### Large scanned document (2026-12-07)

A 32-page scanned PDF of 15.7 MiB (just under the 16 MiB cap), OCR with Tesseract on a shared 2-vCPU container,
with a second worker trying to claim the job every 5 s:

| Code | Parse time | Rival claims | Outcome |
|---|---|---|---|
| Before ADR-104 | 76 s | 1 (at about 60 s) | first worker's finish refused; job re-queued, attempt 2 |
| With renewal | 76 s | 0 of 15 | parsed on attempt 1, 538 blocks |

OCR runs at about 2.2 s per page here, so any scanned PDF over roughly 27 pages needed more than one lease.

## Production mapping (not yet deployed)

- **Backups.** RDS automated backups with point-in-time recovery. As far as we know, RDS ships transaction logs
  every few minutes, so the data-loss window is minutes rather than a day; confirm against the AWS documentation
  and the configured retention before stating an RPO to a customer. Proposed pilot targets remain RPO ≤ 24 h and
  RTO ≤ 8 h until an RDS restore has been drilled.
- **Restore drill in AWS.** Restore a snapshot to a new instance, run the same checks (policies, grants, answers,
  audit chain), point a staging task at it, ask a question. Not done.
- **Workers.** ECS sends SIGTERM and waits `stopTimeout` (30 s by default) before SIGKILL; a graceful stop finishes the
  current pass, so keep `stopTimeout` above the longest model call (50 s) or accept the 90 s lease recovery.
