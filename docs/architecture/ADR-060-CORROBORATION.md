# ADR-060 — Corroboration instead of duplicate publication

When authority resolution (ADR-054) recommends `corroborate` (another source states the same value as a current rule), the assigned reviewer can corroborate instead of approving or rejecting: the candidate's evidence is attached to that current version as additional support. The version's statement, validity, approval and publication do not change, so no duplicate version or exclusion conflict arises, and answers can cite every source that states the rule.

The decision is bound to the reviewed preview digest, is allowed only when the recommendation is `corroborate` and the target is one of the current overlapping versions of the same claim the reviewer saw, and is recorded as a `corroborated` review status (with the version) and review event. Migration 0043 extends the review status and event constraints.
