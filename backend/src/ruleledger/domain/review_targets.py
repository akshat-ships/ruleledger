"""Review response targets in working days (Monday to Friday; no holiday calendar yet)."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

DEFAULT_TZ = ZoneInfo('Asia/Kolkata')
DEFAULTS = {'high': 1, 'normal': 3}


def add_working_days(start: datetime, days: int, tz=DEFAULT_TZ) -> datetime:
    """`start` plus `days` working days, keeping the local time of day; weekends do not count."""
    if start.tzinfo is None or days < 0:
        raise ValueError('Aware start and non-negative days required')
    local = start.astimezone(tz)
    while local.weekday() >= 5:  # assigned on a weekend: the clock starts Monday morning
        local = (local + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    remaining = days
    while remaining:
        local += timedelta(days=1)
        if local.weekday() < 5:
            remaining -= 1
    return local
