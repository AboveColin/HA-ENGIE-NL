"""The cost of an hour: usage times every part of the rate at that moment."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from engie_nl import DayAheadPrice, MeteringPoint
from homeassistant.util import dt as dt_util

from custom_components.engie_nl.hourly_cost import MarketPrices, hourly_cost
from custom_components.engie_nl.hourly_usage import HourUsage

from .test_tariffs import CET, ELECTRICITY, GAS, part


@pytest.fixture(autouse=True)
def amsterdam():
    before = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/Amsterdam"))
    yield
    dt_util.set_default_time_zone(before)


def hour(moment: datetime, value: float, *, is_peak: bool = True) -> HourUsage:
    return HourUsage(start=moment, value=value, is_peak=is_peak, is_estimated=False)


def point(product_type: str, *, single_tariff: bool = True, start: str = "2026-09-09") -> MeteringPoint:
    return MeteringPoint.from_api({
        "ean": "1", "type": "GAS", "single_tariff": single_tariff,
        "current_product": {"name": "x", "product_type": product_type, "start_date": start},
    })


def gas_price(day: date, price: float) -> DayAheadPrice:
    start = datetime(day.year, day.month, day.day, 6, tzinfo=CET)
    return DayAheadPrice(
        start=start, end=start + timedelta(days=1), price=price, price_ex=None, energy_type="GAS"
    )


NOTHING = MarketPrices([])


def cost(hours, connection, entries, prices=NOTHING) -> list[float]:
    return [round(value, 6) for _, value in hourly_cost(hours, connection, entries, prices)]


@pytest.mark.parametrize(
    ("single_tariff", "is_peak", "rate"), [(True, True, 0.23), (False, True, 0.25), (False, False, 0.23)]
)
def test_a_fixed_contract(single_tariff: bool, is_peak: bool, rate: float) -> None:
    hours = [hour(datetime(2026, 12, 23, 18, tzinfo=CET), 2.0, is_peak=is_peak)]
    connection = point("nondynamisch", single_tariff=single_tariff)
    assert cost(hours, connection, ELECTRICITY) == [pytest.approx(2 * rate)]


def test_a_dynamic_contract_adds_the_price_of_the_gas_day() -> None:
    """Amounts of issue #4: 0.726799 energy tax, and the prices of two gas days."""
    prices = MarketPrices([gas_price(date(2026, 12, 23), 0.81954), gas_price(date(2026, 12, 22), 0.794408)])
    hours = [
        hour(datetime(2026, 12, 23, 5, tzinfo=CET), 1.0),
        hour(datetime(2026, 12, 23, 6, tzinfo=CET), 1.0),
        hour(datetime(2026, 12, 23, 7, tzinfo=CET), 0.0),
    ]
    assert cost(hours, point("dynamisch"), GAS, prices) == [1.521207, 1.546339, 0]


def test_the_rates_of_next_year_start_at_midnight() -> None:
    prices = MarketPrices([gas_price(date(2026, 12, 31), 1.0)])
    hours = [hour(datetime(2026, 12, 31, 23, tzinfo=CET), 1.0), hour(datetime(2027, 1, 1, 0, tzinfo=CET), 1.0)]
    assert cost(hours, point("dynamisch"), GAS, prices) == [1.726799, 1.745699]


def test_an_hour_without_a_price_is_left_out() -> None:
    prices = MarketPrices([gas_price(date(2026, 12, 23), 0.8)])
    hours = [hour(datetime(2026, 12, 23, h, tzinfo=CET), 1.0) for h in (5, 6)]
    hours.append(hour(datetime(2026, 12, 24, 6, tzinfo=CET), 1.0))
    costs = hourly_cost(hours, point("dynamisch"), GAS, prices)
    assert [start.hour for start, _ in costs] == [6]


def test_a_contract_that_is_not_known_as_dynamic_needs_a_supply_rate() -> None:
    """Energy tax alone would give a cost that looks right and is too low."""
    hours = [hour(datetime(2026, 12, 23, 12, tzinfo=CET), 1.0)]
    assert cost(hours, point("nondynamisch"), GAS) == []
    supply = part("G_Totaal_Tarief_Levering", 0.64, 0.13)
    assert cost(hours, point("nondynamisch"), [*GAS, supply]) == [1.496799]


def test_the_hours_before_a_dynamic_contract_use_the_fixed_rate() -> None:
    supply = part("G_Totaal_Tarief_Levering", 0.64, 0.13, end="2026-12-01T00:00:00+01:00")
    prices = MarketPrices(gas_price(date(2026, 11, 29) + timedelta(days=d), 0.5) for d in range(4))
    hours = [hour(datetime(2026, 11, 30, 12, tzinfo=CET), 1.0), hour(datetime(2026, 12, 1, 12, tzinfo=CET), 1.0)]
    connection = point("dynamisch", start="2026-12-01")
    assert cost(hours, connection, [*GAS, supply], prices) == [1.496799, 1.226799]


def test_the_hour_that_the_clock_goes_back() -> None:
    """ENGIE has usage for both hours and a price for the second one only."""
    summer, winter = timezone(timedelta(hours=2)), CET
    second = datetime(2026, 10, 25, 2, tzinfo=winter)
    price = DayAheadPrice(
        start=second, end=second + timedelta(hours=1), price=0.1, price_ex=None, energy_type="ELK"
    )
    hours = [hour(datetime(2026, 10, 25, 2, tzinfo=summer), 1.0), hour(second, 1.0)]
    tax = part("E_Tarief_Energiebelasting", 0.1, 0.01, feed_in="ALSO")
    costs = hourly_cost(hours, point("dynamisch"), [tax], MarketPrices([price]))
    assert [(start, round(value, 6)) for start, value in costs] == [(second, 0.21)]
