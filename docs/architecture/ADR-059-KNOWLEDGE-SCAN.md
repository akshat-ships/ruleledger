# ADR-059 — Background scan for outdated and disagreeing rules

Adapts the legacy MVP's conflict scan (`app/graph/conflicts.py`) to Ruleledger. Because one catalog claim per (topic, label, scope) and the claim-version exclusion constraint already prevent two current versions of one rule, the scan looks for what remains:

- `outdated_source`: a version in force now or later whose every evidence source an owner has marked superseded (typically after accepting a supersession proposal, ADR-058). The old rule keeps answering until someone re-confirms it from the current source or retires it.
- `value_disagreement`: two current versions of different claims that are nearest neighbours by embedding (same model, cosine distance ≤ 0.15, at most 4 neighbours each), apply to the same scope, overlap in valid time, and whose typed values deterministically differ. A scoped exception is not a disagreement with the general rule. Wording-only differences are not reported; there is no model judgement in the scan.

Findings live in `knowledge_findings` (migration 0042) and never change knowledge. The scan is idempotent: refreshed findings keep their identity, open findings not seen again become `cleared`, and decided findings (resolved/dismissed by an owner) are not reopened. Listing shows a finding only to an owner or reviewer who can read the evidence on both sides; only owners decide.

The worker gains a `governance` lane (also in `all`) that scans each workspace with sources at most every 15 minutes per worker. The staging worker role reads `source_authority` for this and finds workspaces through the organization-fenced `workspace_sources`.

Not included: model-judged disagreements between differently worded statements, self-contradiction within one source, and retiring facts removed between versions.
