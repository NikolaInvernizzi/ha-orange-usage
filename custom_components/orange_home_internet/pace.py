"""Compare the peak usage with an even spread over the billing period."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from .api import OrangeData

BELGIUM = ZoneInfo("Europe/Brussels")


@dataclass(frozen=True, slots=True)
class Pace:
    """Where the user is in the period, and how the peak usage compares."""

    used_percentage: float | None
    period_progress: float | None
    allowance: float | None
    difference: float | None

    @property
    def status(self) -> str | None:
        """Return whether more was used than the period allows so far."""
        if self.difference is None:
            return None
        return "ahead" if self.difference > 0 else "within"


def period_progress(data: OrangeData, now: datetime) -> float | None:
    """Return the current day as a share of the period: day 15 of 30 is 50%."""
    if data.period_start is None or data.period_end is None:
        return None
    first = data.period_start.astimezone(BELGIUM).date()
    last = data.period_end.astimezone(BELGIUM).date()
    days = (last - first).days + 1
    if days < 1:
        return None
    day = (now.astimezone(BELGIUM).date() - first).days + 1
    return min(max(day, 0), days) / days * 100


def calculate_pace(data: OrangeData, limit: float, now: datetime) -> Pace:
    """Compare the peak usage with the limit."""
    progress = period_progress(data, now)
    used = data.used_peak
    allowance = None if progress is None else limit * progress / 100
    return Pace(
        used_percentage=None if used is None else used / limit * 100,
        period_progress=progress,
        allowance=allowance,
        difference=None if used is None or allowance is None else used - allowance,
    )
