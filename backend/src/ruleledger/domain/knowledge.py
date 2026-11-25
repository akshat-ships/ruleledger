"""Minimal immutable published claim and provenance contracts.

Business applicability is not a permission grant. These objects must only be
used with an independently authorized repository/application context.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Mapping

from .temporal import KnowledgeTime


def _required(value: str, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be non-empty")


@dataclass(frozen=True, slots=True)
class Applicability:
    """Exact, explicit dimensions of applicability; empty is general scope.

    No precedence or permission inference is implied by matching a scope.
    """

    dimensions: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        keys: set[str] = set()
        normalized: list[tuple[str, str]] = []
        for name, value in self.dimensions:
            _required(name, "scope dimension")
            _required(value, "scope value")
            if name in keys:
                raise ValueError("Scope dimensions must be unique")
            keys.add(name)
            normalized.append((name, value))
        object.__setattr__(self, "dimensions", tuple(sorted(normalized)))

    def matches(self, context: Mapping[str, str]) -> bool:
        return all(context.get(name) == value for name, value in self.dimensions)


@dataclass(frozen=True, slots=True)
class EvidenceReference:
    """A stable pointer to immutable evidence; resolving it requires authorization."""

    organization_id: str
    source_id: str
    revision_id: str
    locator: str

    def __post_init__(self) -> None:
        for name in ("organization_id", "source_id", "revision_id", "locator"):
            _required(getattr(self, name), name)


@dataclass(frozen=True, slots=True)
class PublishedClaim:
    """A dated claim, not an approval command or an externally queryable record.

    Authorization, approval, conflict resolution and persistence constraints are
    intentionally separate application concerns, not inferred from this type.
    """

    organization_id: str
    workspace_id: str
    claim_id: str
    version_id: str
    statement: str
    time: KnowledgeTime
    applicability: Applicability
    evidence: tuple[EvidenceReference, ...]
    publication_id: str

    def __post_init__(self) -> None:
        for name in (
            "organization_id", "workspace_id", "claim_id", "version_id",
            "statement", "publication_id",
        ):
            _required(getattr(self, name), name)
        evidence = tuple(self.evidence)
        if not evidence:
            raise ValueError("Published claims require evidence")
        if any(item.organization_id != self.organization_id for item in evidence):
            raise ValueError("Evidence must belong to the claim's organization")
        object.__setattr__(self, "evidence", evidence)

    def matches_business_context(
        self, *, valid_at: datetime, known_at: datetime, context: Mapping[str, str]
    ) -> bool:
        """Temporal/applicability predicate only; never use as access control."""
        return self.time.in_force(valid_at=valid_at, known_at=known_at) and (
            self.applicability.matches(context)
        )
