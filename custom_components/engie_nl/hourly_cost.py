"""What each hour of usage costs, VAT included.

The rules are those of the ENGIE app's own cost calculator: usage times the
supply rate and the energy tax of that hour. A dynamic contract has no supply
rate. There the day-ahead price of the hour comes on top of the other parts.
Fixed charges per day are not included, because they do not depend on usage.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable
from datetime import datetime

from engie_nl import DayAheadPrice, MeteringPoint, ProductInfo
from engie_nl.generated import MGWTariff
from homeassistant.util import dt as dt_util

from .hourly_usage import HourUsage
from .tariffs import has_supply_rate, usage_rate

DYNAMIC_PRODUCT_TYPE = "dynamisch"


def is_dynamic(product: ProductInfo | None) -> bool:
    """Whether a product follows the day-ahead prices."""
    return product is not None and (product.product_type or "").lower() == DYNAMIC_PRODUCT_TYPE


def _applies_at(product: ProductInfo, moment: datetime) -> bool:
    day = dt_util.as_local(moment).date()
    return (product.start_date is None or product.start_date <= day) and (
        product.end_date is None or day <= product.end_date
    )


class MarketPrices:
    """Finds the day-ahead price of a moment."""

    def __init__(self, prices: Iterable[DayAheadPrice]) -> None:
        self._prices = sorted((p for p in prices if p.start and p.end), key=lambda p: p.start)
        self._starts = [p.start for p in self._prices]

    def at(self, moment: datetime) -> float | None:
        """Return the price per kWh or m3, or None when ENGIE did not send one."""
        index = bisect_right(self._starts, moment) - 1
        if index < 0 or moment >= self._prices[index].end:
            return None
        return self._prices[index].price


def hourly_cost(
    hours: Iterable[HourUsage],
    point: MeteringPoint,
    entries: list[MGWTariff],
    market_prices: MarketPrices,
) -> list[tuple[datetime, float]]:
    """Return the start and the cost in euros of each hour with a known rate.

    An hour is left out when a part of its rate is missing. A cost without that
    part would look right and be too low.
    """
    product = point.current_product
    costs = []
    for hour in hours:
        rate = usage_rate(
            entries, hour.start, is_peak=hour.is_peak, has_single_tariff=point.single_tariff is not False
        )
        if rate is None:
            continue
        if is_dynamic(product) and _applies_at(product, hour.start):
            market_price = market_prices.at(hour.start)
            if market_price is None:
                continue
            rate += market_price
        elif not has_supply_rate(entries, hour.start):
            continue
        costs.append((hour.start, hour.value * rate))
    return costs
