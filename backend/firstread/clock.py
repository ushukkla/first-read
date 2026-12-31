"""Business time.

The synthetic files are dated around January 5, 2027, and staleness depends on today's date. So the
demo runs on its own clock: it starts at a fixed moment when the database is seeded and then ticks at
normal speed. Every audit entry stores both this time and the real system time.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

OFFICE_TZ = ZoneInfo("America/Chicago")

# Assumption: Tarnfield keeps US federal holidays. Only the ones near the demo dates are listed.
HOLIDAYS = {date(2026, 11, 26), date(2026, 12, 25), date(2027, 1, 1), date(2027, 1, 18), date(2027, 2, 15)}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Clock:
    def __init__(self, base: datetime | None = None, started: datetime | None = None):
        self.base = base
        self.started = started or utcnow()

    @property
    def is_demo(self) -> bool:
        return self.base is not None

    def now(self) -> datetime:
        if self.base is None:
            return utcnow()
        return (self.base + (utcnow() - self.started)).astimezone(timezone.utc)

    def today(self) -> date:
        return self.now().astimezone(OFFICE_TZ).date()


def working_days_between(start: datetime, end: datetime) -> int:
    """Whole working days from start to end, not counting the day of arrival."""
    d, last = start.astimezone(OFFICE_TZ).date(), end.astimezone(OFFICE_TZ).date()
    n = 0
    while d < last:
        d += timedelta(days=1)
        if d.weekday() < 5 and d not in HOLIDAYS:
            n += 1
    return n
