"""The cheapest hours of a day, out of the day-ahead prices."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime

from engie_nl import DayAheadPrice
from homeassistant.util import dt as dt_util

# "Electricity is cheap now" is on in this many hours of a day, a quarter of it.
CHEAP_HOURS_PER_DAY = 6


@dataclass(frozen=True)
class PriceBlock:
    """Consecutive hours and their average price."""

    start: datetime
    end: datetime
    average_price: float


def _prices_of_day(prices: Iterable[DayAheadPrice], day: date) -> list[DayAheadPrice]:
    """Return the complete prices of one local day, in order."""
    return sorted(
        (
            p for p in prices
            if p.start and p.end and p.price is not None and dt_util.as_local(p.start).date() == day
        ),
        key=lambda p: p.start,
    )


def _is_consecutive(prices: list[DayAheadPrice]) -> bool:
    return all(a.end == b.start for a, b in zip(prices, prices[1:]))


def _cheapest_block_of_day(prices: list[DayAheadPrice], hours: int) -> PriceBlock | None:
    candidates = [prices[first:first + hours] for first in range(len(prices) - hours + 1)]
    blocks = [
        PriceBlock(
            start=block[0].start,
            end=block[-1].end,
            average_price=round(sum(p.price for p in block) / hours, 6),
        )
        for block in candidates
        if _is_consecutive(block)
    ]
    return min(blocks, key=lambda block: (block.average_price, block.start), default=None)


def cheapest_block(prices: list[DayAheadPrice] | None, hours: int, now: datetime) -> PriceBlock | None:
    """Return the cheapest block of today, or of tomorrow once today's is over.

    The block is chosen over the whole day, not over the hours that are left.
    It then stays the same during the day, so an automation can rely on it.
    """
    today = dt_util.as_local(now).date()
    days = sorted({dt_util.as_local(p.start).date() for p in prices or [] if p.start})
    block_of_today = _cheapest_block_of_day(_prices_of_day(prices or [], today), hours)
    if block_of_today is not None and now < block_of_today.end:
        return block_of_today
    for day in days:
        if day > today:
            return _cheapest_block_of_day(_prices_of_day(prices or [], day), hours)
    return block_of_today


def is_cheap_now(prices: list[DayAheadPrice] | None, now: datetime) -> bool | None:
    """Return whether this is one of the cheapest hours of today."""
    today = _prices_of_day(prices or [], dt_util.as_local(now).date())
    current = next((p for p in today if p.start <= now < p.end), None)
    if current is None:
        return None
    cheapest = sorted(today, key=lambda p: (p.price, p.start))[:CHEAP_HOURS_PER_DAY]
    return current in cheapest
