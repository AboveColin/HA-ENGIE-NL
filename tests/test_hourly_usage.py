"""Day and month totals out of the hourly data."""

from __future__ import annotations

from datetime import date

import pytest
from engie_nl.generated import UsageData

from custom_components.engie_nl.hourly_usage import last_full_day, month_so_far

TODAY = date(2026, 12, 24)


def usage(unit: str, days: dict[str, list[float]], returned: dict[str, list[float]] | None = None) -> UsageData:
    def rows(by_day: dict[str, list[float]]) -> list[dict]:
        return [
            {"start_date": f"{day}T{hour:02d}:00:00+01:00", "peak": 7 <= hour < 23, "value": value}
            for day, values in by_day.items() for hour, value in enumerate(values)
        ]

    return UsageData.from_api({"unit": unit, "usage": rows(days), "return": rows(returned or {})})


def test_the_newest_day_with_a_last_hour_is_used() -> None:
    data = usage("Wh", {"2026-12-22": [100] * 24, "2026-12-23": [300] * 24, "2026-12-24": [900] * 9})
    day = last_full_day(data, "consumption")
    assert (day.last_day, day.total) == (date(2026, 12, 23), 7.2)


def test_hours_without_usage_count() -> None:
    gas = usage("m3", {"2026-12-23": [0.5] * 20 + [0] * 4})
    assert last_full_day(gas, "consumption").total == 10
    solar = usage("Wh", {"2026-12-23": [0] * 24}, {"2026-12-23": [50] * 24})
    assert last_full_day(solar, "consumption").total == 0
    assert last_full_day(solar, "return").total == 1.2


def test_a_day_without_its_last_hour_is_not_full() -> None:
    assert last_full_day(usage("m3", {"2026-12-23": [0.5] * 23}), "consumption") is None
    assert last_full_day(None, "consumption") is None


def test_month_so_far_leaves_out_other_months() -> None:
    data = usage("Wh", {"2026-11-30": [900] * 24, "2026-12-01": [100] * 24, "2026-12-02": [200] * 24})
    month = month_so_far(data, "consumption", TODAY)
    assert (month.total, month.normal, month.low) == (pytest.approx(7.2), 4.8, 2.4)
    assert month_so_far(data, "consumption", date(2027, 1, 1)) is None
