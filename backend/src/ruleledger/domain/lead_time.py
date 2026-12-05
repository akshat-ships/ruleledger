"""How long a rule change takes, and where it waits (M12).

The case company's claim to beat is "about two weeks from a change being agreed to people following it; target one
day". A change's clock starts when it was first said (the earliest mention in its change case, or when it was
submitted if nobody captured a conversation), and stops at publication; adoption (80% of the people told have
acknowledged it) is measured separately, because it depends on people, not on the process.

Segments, in order:
  pickup      said -> staged       the owner turning what was said into a proposed rule
  step:<name> opened -> approved   each approval step (parallel steps overlap)
  final       chain approved (or staged, without a chain) -> published
  adoption    published -> 80% of those notified acknowledged

Calendar time, in hours. Pure functions; persistence.lead_time reads the timestamps.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from math import ceil
from statistics import median

ADOPTED = 0.8


@dataclass(frozen=True, slots=True)
class StepTiming:
    name: str
    position: int
    opened_at: datetime
    approved_at: datetime | None


@dataclass(frozen=True, slots=True)
class Timeline:
    change_id: str
    statement: str
    said_at: datetime
    staged_at: datetime
    published_at: datetime | None
    steps: tuple[StepTiming, ...] = ()
    notified: tuple[datetime, ...] = ()           # when each person was first told
    acknowledged: tuple[datetime, ...] = ()       # when each of them acknowledged
    noticed_at: datetime | None = None            # when Ruleledger first had a mention (None: typed in by hand)
    extra: dict = field(default_factory=dict)


def hours(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    return round(max((end - start).total_seconds(), 0) / 3600, 2)


def chain_approved_at(steps: tuple[StepTiming, ...]) -> datetime | None:
    if not steps or any(s.approved_at is None for s in steps):
        return None
    return max(s.approved_at for s in steps)


def adopted_at(t: Timeline) -> datetime | None:
    """When 80% of the people told had acknowledged (None until then)."""
    if not t.notified:
        return None
    needed = ceil(len(t.notified) * ADOPTED)
    if len(t.acknowledged) < needed:
        return None
    return sorted(t.acknowledged)[needed - 1]


def segments(t: Timeline) -> list[tuple[str, float | None]]:
    out = [('pickup', hours(t.said_at, t.staged_at))]
    out += [(f'step:{s.name}', hours(s.opened_at, s.approved_at)) for s in t.steps]
    final_start = chain_approved_at(t.steps) if t.steps else t.staged_at
    out.append(('final', hours(final_start, t.published_at)))
    out.append(('adoption', hours(t.published_at, adopted_at(t))))
    return out


def lead_hours(t: Timeline) -> float | None:
    """Said to published."""
    return hours(t.said_at, t.published_at)


def waited_longest(t: Timeline) -> str | None:
    """The segment before publication that took longest (adoption is reported separately)."""
    done = [(h, name) for name, h in segments(t) if h is not None and name != 'adoption']
    return max(done)[1] if done else None


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(ceil(p * len(ordered)) - 1, 0)  # nearest rank
    return ordered[rank]


def summary(timelines: list[Timeline]) -> dict:
    published = [t for t in timelines if t.published_at is not None]
    totals = [lead_hours(t) for t in published]
    by_segment: dict[str, list[float]] = {}
    for t in published:
        for name, h in segments(t):
            if h is not None:
                key = 'step' if name.startswith('step:') else name
                by_segment.setdefault(key, []).append(h)
    bottlenecks: dict[str, int] = {}
    for t in published:
        name = waited_longest(t)
        if name:
            key = 'step' if name.startswith('step:') else name
            bottlenecks[key] = bottlenecks.get(key, 0) + 1
    adoption = [adopted_at(t) is not None for t in published if t.notified]
    return dict(published=len(published),
                lead_hours_median=round(median(totals), 2) if totals else None,
                lead_hours_p90=percentile(totals, 0.9),
                within_one_day=round(sum(h <= 24 for h in totals) / len(totals), 4) if totals else None,
                segment_hours_median={k: round(median(v), 2) for k, v in by_segment.items()},
                waited_longest=bottlenecks,
                adopted_share=round(sum(adoption) / len(adoption), 4) if adoption else None)
