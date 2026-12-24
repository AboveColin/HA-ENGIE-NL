"""Totals out of ENGIE's hourly smart-meter data.

Only the standard library and the client's models are used here.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from engie_nl.generated import Usage, UsageData

Direction = Literal["consumption", "return"]


@dataclass(frozen=True)
class HourUsage:
    """One hour, in kWh or m3."""

    start: datetime
    value: float
    is_peak: bool
    is_estimated: bool


@dataclass(frozen=True)
class PeriodUsage:
    """The total of a period, split by the peak flag of each hour."""

    first_day: date
    last_day: date
    normal: float
    low: float
    is_estimated: bool

    @property
    def total(self) -> float:
        """Both parts together."""
        return round(self.normal + self.low, 3)


def hours_of(usage_data: UsageData | None, direction: Direction) -> list[HourUsage]:
    """Return the reported hours in kWh or m3, oldest first."""
    if usage_data is None:
        return []
    rows: Iterable[Usage] = usage_data.usage if direction == "consumption" else usage_data.return_
    # Electricity comes in Wh, gas in m3.
    divisor = 1000 if (usage_data.unit or "").lower() == "wh" else 1
    hours = [
        HourUsage(
            start=row.start_date,
            value=row.value / divisor,
            is_peak=bool(row.peak),
            is_estimated=row.raw.get("is_estimated") is True,
        )
        for row in rows
        if row.start_date is not None and row.value is not None
    ]
    return sorted(hours, key=lambda hour: hour.start)


def _total(hours: list[HourUsage]) -> PeriodUsage:
    return PeriodUsage(
        first_day=hours[0].start.date(),
        last_day=hours[-1].start.date(),
        normal=round(sum(h.value for h in hours if h.is_peak), 3),
        low=round(sum(h.value for h in hours if not h.is_peak), 3),
        is_estimated=any(h.is_estimated for h in hours),
    )


def last_full_day(usage_data: UsageData | None, direction: Direction) -> PeriodUsage | None:
    """Return the newest day whose last hour the smart meter has reported."""
    hours_by_day: dict[date, list[HourUsage]] = {}
    for hour in hours_of(usage_data, direction):
        hours_by_day.setdefault(hour.start.date(), []).append(hour)
    full_days = [day for day, hours in hours_by_day.items() if hours[-1].start.hour == 23]
    return _total(hours_by_day[max(full_days)]) if full_days else None


def month_so_far(usage_data: UsageData | None, direction: Direction, today: date) -> PeriodUsage | None:
    """Return the total of the current month, or None without any hour of it."""
    hours = [
        hour for hour in hours_of(usage_data, direction)
        if (hour.start.year, hour.start.month) == (today.year, today.month)
    ]
    return _total(hours) if hours else None
