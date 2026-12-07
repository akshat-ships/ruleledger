# ADR-104 — Parse jobs renew their lease while they work

M29.

**Context.** `claim_job` gave every parse a flat 60 s lease and nothing renewed it. `finish_job` correctly refuses an
attempt whose lease has lapsed, so a parse that takes longer than a minute loses its work: another worker claims
the job, and after three lost attempts it is marked `attempts_exhausted` without ever being unparseable. Since M15
raised binary uploads to 16 MiB and added OCR, this is reachable with ordinary documents. Measured here: a 32-page
scanned PDF of 15.7 MiB takes 76 s (about 2.2 s per page with Tesseract); on the old code a second worker took the
job at about 60 s and the first worker's finish was refused.

**Decision.**

- A parse holds a 60 s lease and a background heartbeat renews it every 20 s (`renew_lease`), only while the same
  attempt still owns it (same token, lease not yet lapsed). A failed renewal stops the heartbeat; the attempt's
  finish is then refused by the existing fence. Fencing in `finish_job` is unchanged.
- Renewal stops at a ceiling of 2 min + 1 min per MiB, at most 15 min. A hung parser therefore still loses the job
  and is retried like any lost attempt; a document cannot hold a worker for ever.
- The heartbeat uses the worker's own connection. The parser never touches the database while it runs, and psycopg
  serialises access, so no second connection is opened per job. The heartbeat is joined before the job is finished.
- Fetching a large object from evidence storage happens inside the heartbeat too.

**Rejected.** Scaling the initial lease by size alone (still a guess, and a crashed worker would hold big jobs for
minutes). Per-page renewal from inside the parsers (more precise liveness, but it threads a callback through every
format's parser; the ceiling gives the bound that matters).

**Consequences.** Crash recovery for parsing stays ≤ 60 s. A slow but alive parse is no longer retried or failed.
Tested with a short lease: a parse longer than the lease finishes once and is never claimed by a rival; a killed
worker is recovered by another; a lost lease stops renewal and writes nothing; the ceiling lets a hung parse lapse;
unparseable and failing documents keep their outcomes.
