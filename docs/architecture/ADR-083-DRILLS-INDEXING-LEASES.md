# ADR-083 — Drills, automatic embedding indexing, and shorter answer leases

Second part of M9.

**Context.** The plan asked for load and recovery drills. Building them against real API and worker processes with
least-privilege roles exposed three things the in-process tests had not:

1. Nothing in the application ever created claim embeddings. ADR-011 and ADR-022 left "automatic embedding
   indexing" pending, and it was never picked up. In a deployment, vector search returned nothing and the knowledge
   scan's `value_disagreement` check (which compares embedding neighbours) could never fire. The M9a harness hid this
   by indexing embeddings itself.
2. A first indexer used `SELECT … FOR SHARE`, which needs UPDATE on `claim_versions`; the worker role rightly has
   only SELECT, so the stage failed in the drill and passed in superuser tests.
3. A hard-killed worker held its question for the full 5-minute lease.

**Decisions.**

- *Indexing.* A worker stage `index` (answer lane) embeds every published version that has no embedding for the
  approved embedding model, through the governed, metered route. It skips erased versions, writes only if the
  statement is unchanged, and processes 10 versions per pass so it cannot exhaust the per-minute model budget that
  answers share. Embeddings grant no access: vector search applies the same evidence, time and applicability
  predicate as lexical search. The evaluation harness now uses this indexer instead of its own.
- *Erasure versus indexing.* A transaction-level advisory lock per organization replaces the row lock: shared
  while the indexer checks and writes, exclusive for the whole source purge. Otherwise an embedding of erased text
  could be written after the purge deleted embeddings; that would not show in the text canary scan. Tested with
  an uncommitted purge holding the lock.
- *Leases.* Answer leases are 90 s and renewed before every model call (the existing liveness check now renews).
  90 s outlasts the longest model call (5 s connect + 45 s read). An expired lease is never revived by the old
  worker. Crash recovery went from 304 s to 94 s in the drill.
- *Drills.* `ops/drills` builds a scratch database with synthetic staging's migrations and roles, runs the API
  and workers as separate processes, and runs three drills (load, crash, backup/restore and serve). Correctness
  and recovery are gated; timings are recorded because they depend on the machine. Weekly CI workflow.

**Consequences and limits.**

- The index stage adds one metered embedding call per published version (the synthetic product-flow test now counts
  six calls instead of five).
- Drill timings come from a 2-vCPU container with simulated model latency; production capacity needs staging with
  live models. No RDS restore has been drilled.
- Extraction (5 min) and connector (10 min) leases are unchanged; they are background work.
