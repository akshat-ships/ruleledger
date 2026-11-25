"""Dual-clock intervals for published knowledge, independent of authorization."""

from dataclasses import dataclass
from datetime import UTC, datetime


def utc_instant(value: datetime) -> datetime:
    """Reject naive timestamps: a caller must resolve business dates and zones."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("A timezone-aware datetime is required")
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class Interval:
    """Half-open interval [start, end); None end means unbounded."""

    start: datetime
    end: datetime | None = None

    def __post_init__(self) -> None:
        start = utc_instant(self.start)
        end = utc_instant(self.end) if self.end is not None else None
        if end is not None and end <= start:
            raise ValueError("Interval end must be strictly after start")
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)

    def contains(self, instant: datetime) -> bool:
        instant = utc_instant(instant)
        return self.start <= instant and (self.end is None or instant < self.end)


@dataclass(frozen=True, slots=True)
class KnowledgeTime:
    """Business validity and when the engine knew that version are independent."""

    valid: Interval
    recorded: Interval

    def in_force(self, *, valid_at: datetime, known_at: datetime) -> bool:
        # Normalize both inputs even when the first interval does not match.
        valid_at, known_at = utc_instant(valid_at), utc_instant(known_at)
        return self.valid.contains(valid_at) and self.recorded.contains(known_at)
