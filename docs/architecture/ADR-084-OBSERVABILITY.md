# ADR-084 — Observability without content

Third part of M9.

**Context.** Before this, the product logged one line ("Worker stage failed: <stage>", without even the error type),
had no metrics and only a liveness check. Operators could not see queues, retries, the embedding backlog or model
spend. Logs are also a classic leak path for the content this product exists to protect.

**Decisions.**

- *Logs.* JSON lines from a formatter that accepts only an event name and allow-listed scalar fields (identifiers,
  status, durations, error class). Arguments, exception messages and tracebacks are dropped. Configured at the
  process entry points (worker main, AWS and staging app factories), not when building the app, so tests keep
  their own logging.
- *API.* One `http.request` event per request with the route template (not the path or query string), status,
  duration and a request id (accepted from `X-Request-Id` only if it is a plain identifier, always returned).
  `/health/ready` checks the read role's connection and row security, with no detail on failure.
- *Metrics.* Workers write CloudWatch Embedded Metric Format lines: stage counters per lane (deltas), and an
  organization snapshot computed from the database (queues, oldest waiting question, retries, failures, embedding
  backlog, notification and Teams backlogs, model calls, budget used). No in-process aggregation across processes is
  needed, and no CloudWatch API permission: the existing log permissions suffice. The same snapshot is an admin
  command, `ops-status`.
- *Proof.* Unit tests plant a canary in a request body, path, query string, exception message and log arguments.
  The load drill runs the real processes on their real roles and fails if a snapshot is missing, a stage failed, any
  line is not JSON, or any suite question or rule text appears in any process log.
- *Dependabot.* Held-back majors that cannot work yet (`@types/node` beyond the runtime, TypeScript beyond what
  typescript-eslint supports, Tailwind 4, ESLint majors); GitHub Actions updates grouped.

**Consequences and limits.**

- Alarms, metric filters, dashboards and an alert topic are specified in MONITORING.md but not deployed (AWS
  runtime excluded so far). No tracing.
- Upload screening runs under its own role and is not in the snapshot.
- Access logs grow with polling: about one line per second per question being answered.
- No single command disables a person immediately (RUNBOOKS R10); deprovisioning goes through Entra.
