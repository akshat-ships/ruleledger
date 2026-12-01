# ADR-058 — Document metadata and owner-reviewed supersession

Ports the deterministic parts of the legacy MVP's metadata inference (`app/ingest/metadata.py`) and version linking (`app/ingest/versions.py`). The MVP's model classifier is not ported; fields the patterns cannot settle stay empty rather than guessed.

At parse time (inside the parser job's transaction) each revision gets `revision_metadata`: title, version, reference code, effective date, document date, valid-until, owner, status hint, supersedes, scope and document type. Evidence, strongest first: two-cell header-table rows, "Key: value" lines near the top, e-mail headers, the title heading, then the origin's file name. Every field stores the block locator it came from (or `origin`) and a confidence, so metadata is citable like any evidence. Numeric dates are read day-first (Indian convention).

Sources in the same workspace are versions of one document when their reference codes match, or, without codes, when their normalized titles (versions, years, draft/final removed; at least two words) are ≥ 0.85 similar and their document types agree. The newer one has the higher version, else the later effective or document date; when neither decides, nothing is proposed. Different revisions of one source are not supersession between sources. Matches become `source_version_proposals`; arrival order does not matter.

Proposals change nothing. An owner who can read both revisions accepts or rejects with a rationale; acceptance marks the older source `superseded` in `source_authority` (so ADR-054 resolution stops letting it win) and gives the newer source the predecessor's rank if it had none. Migration 0040 also adds the insert/update row policies and governance-role grants that `source_authority` writes require.

Not included: retiring facts that disappeared between versions (the MVP's retire review item) and carrying unchanged passages forward; both belong with the M2 conflict scan.
