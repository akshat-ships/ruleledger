# ADR-099: Who may read an uploaded document

Status: accepted (M21, 2026-12-06). Amends ADR-034.

## Context

ADR-034 released an uploaded document with explicit grants to its owner and optionally the assigned reviewer, for
24 hours, and deliberately granted no one else. Nothing widened or renewed those grants. Answers quote a rule only to
people who may read every passage it cites, so a rule published from an uploaded SOP was never answered for the
processors who follow it, and after a day not for the owner either. Uploaded SOPs are the main body of rules.

## Decision

- An owner records an **audience** for each non-connector source: everyone in the workspace, reviewers and owners,
  or owners only, with a reason (`source_audiences`, migration 0071). It is audited with the previous value and can be
  changed at any time. Connector sources are refused: their audience is the provider's (channel members, consenting
  people).
- A worker stage (`audience`, every five minutes) turns the audience into per-person, per-revision grants that last
  two days and are renewed while the person is an active member in the audience; grants of people who left or
  changed role are revoked. New joiners gain access within minutes. Answers also check active membership at query
  time, so a leaver loses answers immediately.
- Uploads nobody has decided on stay with the owners, renewed instead of lapsing; the reviewer's 24-hour release
  access runs its course as before. Sources show "Readable by: owners only (not decided yet)" in red until an owner
  decides.
- Least privilege: the governance role records the decision only (INSERT/UPDATE on `source_audiences`); it still
  cannot create grants. Only the worker writes grants.

## Consequences

- Rules from uploaded SOPs can be answered for the whole team once an owner says so; access follows membership.
- A source shared between two workspaces is not expected (uploads belong to one); if it happens, the stricter
  workspace's revocations apply to the shared grants.
- Forwarded email (next) uses the same audience control.
