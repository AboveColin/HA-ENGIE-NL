"""Hourly usage as long-term statistics, which the Energy dashboard can use.

ENGIE reports a day afterwards. A sensor would book that usage on the hour of
the poll, so the hours go into the recorder as external statistics instead.
"""

from __future__ import annotations

import logging
from datetime import timedelta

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

from engie_nl import EngieError

from .const import DOMAIN
from .coordinator import EanData, EngieCoordinator
from .hourly_usage import Direction, HourUsage, hours_of

try:
    from homeassistant.components.recorder.models import StatisticMeanType
except ImportError:  # Home Assistant before 2025.10
    StatisticMeanType = None  # type: ignore[assignment,misc]

_LOGGER = logging.getLogger(__name__)


def statistic_id(ean_data: EanData, direction: Direction) -> str:
    """Return the id of one series, for example engie_nl:gas_8716..._consumption."""
    return f"{DOMAIN}:{ean_data.energy}_{ean_data.point.ean}_{direction}"


def _metadata(ean_data: EanData, direction: Direction) -> StatisticMetaData:
    is_gas = ean_data.energy == "gas"
    unit = UnitOfVolume.CUBIC_METERS if is_gas else UnitOfEnergy.KILO_WATT_HOUR
    metadata = {
        "source": DOMAIN,
        "statistic_id": statistic_id(ean_data, direction),
        "name": f"ENGIE {'Gas' if is_gas else 'Elektriciteit'} {(ean_data.point.ean or '')[-4:]} {direction}",
        "unit_of_measurement": unit,
        "has_sum": True,
    }
    if StatisticMeanType is None:
        metadata["has_mean"] = False
    else:
        metadata["mean_type"] = StatisticMeanType.NONE
        metadata["unit_class"] = STATISTIC_UNIT_TO_UNIT_CONVERTER[unit].UNIT_CLASS
    return metadata  # type: ignore[return-value]


async def _sum_before(hass: HomeAssistant, series: str, first_hour: HourUsage) -> float | None:
    """Return the running total before an hour, or None for an empty series."""
    recorder = get_instance(hass)
    start = dt_util.as_utc(first_hour.start)
    rows = await recorder.async_add_executor_job(
        statistics_during_period, hass, start, start + timedelta(hours=1), {series}, "hour", None,
        {"state", "sum"},
    )
    if rows.get(series):
        row = rows[series][0]
        return (row["sum"] or 0) - (row["state"] or 0)
    last = await recorder.async_add_executor_job(get_last_statistics, hass, 1, series, True, {"sum"})
    if not last.get(series):
        return None
    if last[series][0]["start"] < start.timestamp():
        return last[series][0]["sum"] or 0
    return 0


async def async_import_hourly_usage(hass: HomeAssistant, coordinator: EngieCoordinator) -> None:
    """Write the hours of the last poll. The first time, fetch older hours too.

    Every poll writes its whole window again, so an hour that ENGIE corrects or
    adds later is corrected here too. A row for the same hour replaces the old one.
    """
    if RECORDER_DOMAIN not in hass.config.components:
        return
    for ean, ean_data in coordinator.data.eans.items():
        if ean_data.energy is None:
            continue
        for direction in ("consumption", "return"):
            hours = hours_of(ean_data.hourly_usage, direction)
            if not hours:
                continue
            series = statistic_id(ean_data, direction)
            running_total = await _sum_before(hass, series, hours[0])
            if running_total is None:
                if direction == "return" and not any(hour.value for hour in hours):
                    # A home without solar panels gets a row of zeros.
                    continue
                try:
                    history = await coordinator.async_fetch_usage_history(ean)
                except EngieError as err:
                    _LOGGER.debug("No older hourly usage, trying again at the next poll: %s", err)
                    continue
                hours = hours_of(history, direction) or hours
                running_total = 0
            rows = []
            for hour in hours:
                running_total += hour.value
                rows.append(
                    StatisticData(
                        start=dt_util.as_utc(hour.start), state=hour.value, sum=round(running_total, 6)
                    )
                )
            async_add_external_statistics(hass, _metadata(ean_data, direction), rows)
