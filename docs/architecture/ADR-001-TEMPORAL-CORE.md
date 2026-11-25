# ADR-001 — Pure temporal domain foundation

Status: proposed for review, 26 November 2026.

Retain the legacy concept of half-open valid and transaction time intervals. Express the temporal invariants in a small dependency-free Python 3.12 package before porting SQLAlchemy repositories. All instants are timezone aware and normalized to UTC; business dates must be mapped to a customer-approved timezone by a future application layer. A missing effective start is a review issue, not an implicit current date. A published claim references a stable organization/workspace identity, claim and version IDs, publication ID, and immutable evidence revisions. Business applicability is explicit and independent of access; no precedence or permission inference in the domain predicate.

Alternatives: port the ORM first (rejected for initial slice because it couples semantics to legacy tenancy/storage), introduce a new graph DB (not justified by evidence), or rely on a managed RAG service for history (would lose explicit temporal semantics). Next: storage schema and application publication transaction; enforce stable identity, temporal correction/overlap constraints, approved authority and authorization before adding any external query interface. Domain contracts alone are not a security or persistence boundary.
