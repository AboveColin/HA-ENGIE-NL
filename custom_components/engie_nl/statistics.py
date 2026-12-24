"""Hourly usage and its cost as long-term statistics, for the Energy dashboard.

ENGIE reports a day afterwards. A sensor would book that usage on the hour of
the poll, so the hours go into the recorder as external statistics instead.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from functools import partial
from typing import Literal

from homeassistant.components.recorder import DOMAIN as RECORDER_DOMAIN, get_instance
from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
from homeassistant.components.recorder.statistics import (
    STATISTIC_UNIT_TO_UNIT_CONVERTER,
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from engie_nl import DayAheadPrice, EngieError
from engie_nl.generated import MGWTariff, UsageData

from .const import DOMAIN
from .coordinator import EanData, EngieCoordinator
from .hourly_cost import MarketPrices, hourly_cost, is_dynamic
from .hourly_usage import Direction, HourUsage, hours_of

try:
    from homeassistant.components.recorder.models import StatisticMeanType
except ImportError:  # Home Assistant before 2025.10
    StatisticMeanType = None  # type: ignore[assignment,misc]

_LOGGER = logging.getLogger(__name__)


type SeriesKind = Literal["consumption", "return", "cost"]
type HourValue = tuple[datetime, float]

# How far back to look for the last row before a window. ENGIE's data can have a
# gap, such as the hour that the clock goes back.
LOOKBACK = timedelta(days=40)


def statistic_id(ean_data: EanData, kind: SeriesKind) -> str:
    """Return the id of one series, for example engie_nl:gas_8716..._consumption."""
    return f"{DOMAIN}:{ean_data.energy}_{ean_data.point.ean}_{kind}"


def _metadata(ean_data: EanData, kind: SeriesKind) -> StatisticMetaData:
    is_gas = ean_data.energy == "gas"
    usage_unit = UnitOfVolume.CUBIC_METERS if is_gas else UnitOfEnergy.KILO_WATT_HOUR
    unit = "EUR" if kind == "cost" else usage_unit
    metadata = {
        "source": DOMAIN,
        "statistic_id": statistic_id(ean_data, kind),
        "name": f"ENGIE {'Gas' if is_gas else 'Elektriciteit'} {(ean_data.point.ean or '')[-4:]} {kind}",
        "unit_of_measurement": unit,
        "has_sum": True,
    }
    if StatisticMeanType is None:
        metadata["has_mean"] = False
    else:
        converter = STATISTIC_UNIT_TO_UNIT_CONVERTER.get(unit)
        metadata["mean_type"] = StatisticMeanType.NONE
        metadata["unit_class"] = converter.UNIT_CLASS if converter else None
    return metadata  # type: ignore[return-value]


async def _sum_before(hass: HomeAssistant, series: str, first_hour: datetime) -> float | None:
    """Return the running total before an hour, or None for an empty series."""
    recorder = get_instance(hass)
    last = await recorder.async_add_executor_job(get_last_statistics, hass, 1, series, True, {"sum"})
    if not last.get(series):
        return None
    start = dt_util.as_utc(first_hour)
    rows = await recorder.async_add_executor_job(
        statistics_during_period, hass, start - LOOKBACK, start + timedelta(hours=1), {series}, "hour",
        None, {"state", "sum"},
    )
    if rows.get(series):
        row = rows[series][-1]
        total = row["sum"] or 0
        return total - (row["state"] or 0) if row["start"] == start.timestamp() else total
    if last[series][0]["start"] < start.timestamp():
        return last[series][0]["sum"] or 0
    return 0


async def _write_hours(
    hass: HomeAssistant,
    metadata: StatisticMetaData,
    hours: list[HourValue],
    read_history: Callable[[], Awaitable[list[HourValue]]],
) -> None:
    """Write the hours of a window, and the history when the series is new.

    A row for the same hour replaces the old one.
    """
    if not hours:
        return
    running_total = await _sum_before(hass, metadata["statistic_id"], hours[0][0])
    if running_total is None:
        try:
            hours = await read_history() or hours
        except EngieError as err:
            _LOGGER.debug("No older hours, trying again at the next poll: %s", err)
            return
        running_total = 0
    rows = []
    for start, value in hours:
        running_total += value
        rows.append(
            StatisticData(start=dt_util.as_utc(start), state=round(value, 6), sum=round(running_total, 6))
        )
    async_add_external_statistics(hass, metadata, rows)


class _History:
    """The older hours of one connection. The usage is read at most once."""

    def __init__(self, coordinator: EngieCoordinator, ean_data: EanData) -> None:
        self._coordinator = coordinator
        self._ean_data = ean_data
        self._usage: UsageData | None = None

    async def _hours(self, direction: Direction) -> list[HourUsage]:
        if self._usage is None:
            self._usage = await self._coordinator.async_fetch_usage_history(self._ean_data.point.ean)
        return hours_of(self._usage, direction)

    async def usage(self, direction: Direction) -> list[HourValue]:
        """Return the usage or the return of each older hour."""
        return [(hour.start, hour.value) for hour in await self._hours(direction)]

    async def cost(self) -> list[HourValue]:
        """Return the cost of each older hour, at the rates of that time."""
        entries = await self._coordinator.async_fetch_tariff_history(self._ean_data)
        return await _cost_of(self._coordinator, self._ean_data, await self._hours("consumption"), entries)


async def _cost_of(
    coordinator: EngieCoordinator, ean_data: EanData, hours: list[HourUsage], entries: list[MGWTariff]
) -> list[HourValue]:
    """Return the cost of each hour. A dynamic contract also needs the prices."""
    if not hours or not entries:
        return []
    prices: list[DayAheadPrice] = []
    if is_dynamic(ean_data.point.current_product):
        prices = await coordinator.async_fetch_market_prices(ean_data, hours[0].start, hours[-1].start)
    return hourly_cost(hours, ean_data.point, entries, MarketPrices(prices))


async def _is_empty(hass: HomeAssistant, series: str) -> bool:
    last = await get_instance(hass).async_add_executor_job(
        get_last_statistics, hass, 1, series, True, {"sum"}
    )
    return not last.get(series)


async def async_import_hourly_usage(hass: HomeAssistant, coordinator: EngieCoordinator) -> None:
    """Write the usage and the cost of the hours of the last poll.

    Every poll writes its whole window again, so an hour that ENGIE corrects or
    adds later is corrected here too.
    """
    if RECORDER_DOMAIN not in hass.config.components:
        return
    for ean_data in coordinator.data.eans.values():
        if ean_data.energy is None:
            continue
        history = _History(coordinator, ean_data)
        for direction in ("consumption", "return"):
            hours = hours_of(ean_data.hourly_usage, direction)
            series = _metadata(ean_data, direction)
            if direction == "return" and not any(hour.value for hour in hours):
                # A home without solar panels gets no row of zeros.
                if await _is_empty(hass, series["statistic_id"]):
                    continue
            values = [(hour.start, hour.value) for hour in hours]
            await _write_hours(hass, series, values, partial(history.usage, direction))
        try:
            costs = await _cost_of(
                coordinator,
                ean_data,
                hours_of(ean_data.hourly_usage, "consumption"),
                ean_data.tariffs.entries if ean_data.tariffs else [],
            )
        except EngieError as err:
            _LOGGER.debug("No prices for the cost of each hour, trying again at the next poll: %s", err)
            continue
        await _write_hours(hass, _metadata(ean_data, "cost"), costs, history.cost)
