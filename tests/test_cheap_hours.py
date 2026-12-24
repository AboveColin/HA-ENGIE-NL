"""The cheapest hours of today and tomorrow."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from engie_nl import DayAheadPrice
from homeassistant.util import dt as dt_util

from custom_components.engie_nl.cheap_hours import cheapest_block, is_cheap_now

ZONE = dt_util.get_time_zone("Europe/Amsterdam")


@pytest.fixture(autouse=True)
def amsterdam():
    before = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(ZONE)
    yield
    dt_util.set_default_time_zone(before)


def day_prices(day: int, prices: list[float]) -> list[DayAheadPrice]:
    first = datetime(2026, 12, day, tzinfo=ZONE)
    return [
        DayAheadPrice(start=first + timedelta(hours=h), end=first + timedelta(hours=h + 1),
                      price=price, price_ex=None, energy_type="ELK")
        for h, price in enumerate(prices)
    ]


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=ZONE)


# One cheap hour at 03:00, three fairly cheap hours from 13:00.
TODAY = [0.30] * 3 + [0.01] + [0.30] * 9 + [0.10] * 3 + [0.30] * 8
TOMORROW = [0.30] * 20 + [0.05] * 4


def test_the_block_follows_its_length() -> None:
    prices = day_prices(24, TODAY)
    assert cheapest_block(prices, 1, at(24, 0)).start == at(24, 3)
    block = cheapest_block(prices, 3, at(24, 0))
    assert (block.start, block.end, block.average_price) == (at(24, 13), at(24, 16), 0.1)


def test_the_block_stays_the_same_until_it_is_over() -> None:
    prices = day_prices(24, TODAY) + day_prices(25, TOMORROW)
    assert cheapest_block(prices, 3, at(24, 15, 59)).start == at(24, 13)
    assert cheapest_block(prices, 3, at(24, 16)).start == at(25, 20)
    # Without tomorrow's prices there is nothing better to show.
    assert cheapest_block(day_prices(24, TODAY), 3, at(24, 16)).start == at(24, 13)


def test_a_gap_in_the_prices_does_not_become_a_block() -> None:
    prices = [p for p in day_prices(24, TODAY) if p.start != at(24, 14)]
    assert cheapest_block(prices, 3, at(24, 0)).start != at(24, 13)


def test_no_prices() -> None:
    assert cheapest_block(None, 2, at(24, 0)) is None
    assert is_cheap_now([], at(24, 0)) is None


def test_six_hours_a_day_are_cheap() -> None:
    prices = day_prices(24, [h / 100 for h in range(24)]) + day_prices(25, [0] * 24)
    assert [h for h in range(24) if is_cheap_now(prices, at(24, h, 30))] == [0, 1, 2, 3, 4, 5]
