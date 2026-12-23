"""Tests for the comparison with the peak limit."""

from __future__ import annotations

from datetime import datetime

import pytest

from custom_components.orange_home_internet.api import OrangeData
from custom_components.orange_home_internet.pace import (
    calculate_pace,
    is_peak_time,
    next_peak_change,
)


def _data(used_peak: float | None = 300, period: bool = True) -> OrangeData:
    start = datetime.fromisoformat("2026-11-25T00:00:00+01:00") if period else None
    end = datetime.fromisoformat("2026-12-24T23:59:59+01:00") if period else None
    return OrangeData("1", None, used_peak, None, start, end, None)


@pytest.mark.parametrize(
    ("now", "progress"),
    [
        ("2026-11-24T12:00:00+01:00", 0),
        ("2026-11-25T00:00:00+01:00", 100 / 30),
        ("2026-12-06T09:00:00+01:00", 40),
        ("2026-12-09T23:59:00+01:00", 50),
        ("2026-12-09T23:30:00+00:00", 1600 / 30),
        ("2026-12-24T23:59:59+01:00", 100),
        ("2026-12-26T12:00:00+01:00", 100),
    ],
)
def test_progress(now, progress) -> None:
    """Days count in Belgian time and stay within the period."""
    pace = calculate_pace(_data(), 3000, datetime.fromisoformat(now))
    assert pace.period_progress == pytest.approx(progress)
    assert pace.allowance == pytest.approx(30 * progress)


@pytest.mark.parametrize(
    ("used", "difference", "status"),
    [(1600, 100, "ahead"), (1500, 0, "within"), (300, -1200, "within")],
)
def test_status(used, difference, status) -> None:
    """Exactly on schedule is not ahead."""
    now = datetime.fromisoformat("2026-12-09T12:00:00+01:00")
    pace = calculate_pace(_data(used), 3000, now)
    assert (pace.difference, pace.status) == (difference, status)
    assert pace.used_percentage == pytest.approx(used / 30)


def test_missing_values() -> None:
    """Nothing is guessed when Orange leaves something out."""
    now = datetime.fromisoformat("2026-12-09T12:00:00+01:00")
    pace = calculate_pace(_data(used_peak=None), 3000, now)
    assert (pace.used_percentage, pace.difference, pace.status) == (None, None, None)
    pace = calculate_pace(_data(period=False), 3000, now)
    assert (pace.period_progress, pace.allowance, pace.status) == (None, None, None)
    assert pace.used_percentage == 10


def test_days_and_data_left() -> None:
    """Today is not a day left, and data left does not go below zero."""
    now = datetime.fromisoformat("2026-12-09T12:00:00+01:00")
    pace = calculate_pace(_data(1600), 3000, now)
    assert (pace.days_left, pace.remaining) == (15, 1400)
    assert calculate_pace(_data(3100), 3000, now).remaining == 0


@pytest.mark.parametrize(
    ("now", "peak", "change"),
    [
        ("2026-12-09T16:59:59+01:00", False, "2026-12-09T17:00:00+01:00"),
        ("2026-12-09T17:00:00+01:00", True, "2026-12-10T00:00:00+01:00"),
        ("2026-12-09T23:59:59+01:00", True, "2026-12-10T00:00:00+01:00"),
        ("2026-12-10T00:00:00+01:00", False, "2026-12-10T17:00:00+01:00"),
        ("2026-07-01T14:59:00+00:00", False, "2026-07-01T17:00:00+02:00"),
        ("2026-10-24T20:00:00+02:00", True, "2026-10-25T00:00:00+02:00"),
        ("2026-10-25T00:30:00+02:00", False, "2026-10-25T17:00:00+01:00"),
    ],
)
def test_peak_time(now, peak, change) -> None:
    """Peak time follows Belgian time, also when the clocks change."""
    now = datetime.fromisoformat(now)
    assert is_peak_time(now) is peak
    assert next_peak_change(now) == datetime.fromisoformat(change)
