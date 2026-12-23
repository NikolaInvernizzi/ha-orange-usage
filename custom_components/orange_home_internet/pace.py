"""Compare the peak usage with an even spread over the billing period."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .api import OrangeData
from .const import PEAK_START_HOUR

BELGIUM = ZoneInfo("Europe/Brussels")


@dataclass(frozen=True, slots=True)
class Pace:
    """Where the user is in the period, and how the peak usage compares."""

    used_percentage: float | None
    remaining: float | None
    days_left: int | None
    period_progress: float | None
    allowance: float | None
    difference: float | None

    @property
    def status(self) -> str | None:
        """Return whether more was used than the period allows so far."""
        if self.difference is None:
            return None
        return "ahead" if self.difference > 0 else "within"


def is_peak_time(now: datetime) -> bool:
    """Return whether data counts towards the peak limit."""
    return now.astimezone(BELGIUM).hour >= PEAK_START_HOUR


def next_peak_change(now: datetime) -> datetime:
    """Return when peak time starts or ends."""
    today = now.astimezone(BELGIUM).date()
    if is_peak_time(now):
        change = datetime.combine(today + timedelta(days=1), time(), BELGIUM)
    else:
        change = datetime.combine(today, time(PEAK_START_HOUR), BELGIUM)
    return change.astimezone(UTC)


def period_day(data: OrangeData, now: datetime) -> tuple[int, int] | None:
    """Return the current day and the number of days in the period."""
    if data.period_start is None or data.period_end is None:
        return None
    first = data.period_start.astimezone(BELGIUM).date()
    last = data.period_end.astimezone(BELGIUM).date()
    days = (last - first).days + 1
    if days < 1:
        return None
    day = (now.astimezone(BELGIUM).date() - first).days + 1
    return min(max(day, 0), days), days


def calculate_pace(data: OrangeData, limit: float, now: datetime) -> Pace:
    """Compare the peak usage with the limit."""
    today = period_day(data, now)
    # Today counts as a full day: day 15 of 30 is 50%, with 15 days left.
    progress = None if today is None else today[0] / today[1] * 100
    used = data.used_peak
    allowance = None if progress is None else limit * progress / 100
    return Pace(
        used_percentage=None if used is None else used / limit * 100,
        remaining=None if used is None else max(limit - used, 0),
        days_left=None if today is None else today[1] - today[0],
        period_progress=progress,
        allowance=allowance,
        difference=None if used is None or allowance is None else used - allowance,
    )
