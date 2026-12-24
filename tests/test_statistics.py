"""Hourly usage in the recorder, and the calendar of Happy Hours."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from engie_nl.generated import P4, HappyHoursResponse, MGWTariffsResponse
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticData, StatisticMeanType
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    statistics_during_period,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.engie_nl.const import DOMAIN
from custom_components.engie_nl.statistics import _sum_before, async_import_hourly_usage
from tests.conftest import CUSTOMER, EAN_E

SERIES = f"engie_nl:electricity_{EAN_E}_consumption"


def answers(value_by_days_ago: dict[int, float]) -> AsyncMock:
    """Answer like the gateway: only the days in the requested period, in Wh."""

    async def readings(body: list[dict]) -> list[P4]:
        midnight = dt_util.start_of_local_day()
        first = min(dt_util.dt.datetime.strptime(row["start_date"], "%d-%m-%Y").date() for row in body)
        usage = [
            {"start_date": (midnight - timedelta(days=ago) + timedelta(hours=h)).isoformat(),
             "peak": False, "value": value}
            for ago, value in sorted(value_by_days_ago.items(), reverse=True) for h in range(24)
            if (midnight - timedelta(days=ago)).date() >= first
        ]
        no_return = [{**row, "value": 0} for row in usage]
        return [
            P4.from_api({"ean": row["ean"], "data": {"unit": "Wh", "usage": usage, "return": no_return}})
            for row in body if row["ean"] == EAN_E
        ]

    return AsyncMock(side_effect=readings)


async def daily_change(hass: HomeAssistant) -> list[float]:
    await async_wait_recording_done(hass)
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, dt_util.utcnow() - timedelta(days=200), None, {SERIES},
        "hour", None, {"change", "sum"},
    )
    return [round(sum(r["change"] for r in rows[SERIES]), 3), round(rows[SERIES][-1]["sum"], 3), len(rows[SERIES])]


async def test_history_then_corrections(
    recorder_mock, hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock,
    config_entry: MockConfigEntry,
) -> None:
    # 100 days ago is only in the history, not in the window of a poll.
    mock_client.meter.p4_readings = answers({100: 1000, 2: 1000, 1: 0})
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert await daily_change(hass) == [48.0, 48.0, 72]

    # The next poll has other values for yesterday, and replaces them.
    mock_client.meter.p4_readings = answers({100: 1000, 2: 1000, 1: 500})
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert await daily_change(hass) == [60.0, 60.0, 72]
    # The history is only fetched once: this was one request, for the poll.
    assert mock_client.meter.p4_readings.await_count == 1

    # Writing the same hours again changes nothing.
    await async_import_hourly_usage(hass, config_entry.runtime_data)
    assert await daily_change(hass) == [60.0, 60.0, 72]


async def test_no_series_for_return_without_solar_panels(
    recorder_mock, hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock,
    config_entry: MockConfigEntry,
) -> None:
    mock_client.meter.p4_readings = answers({1: 100})
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    series = SERIES.replace("consumption", "return")
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, dt_util.utcnow() - timedelta(days=9), None, {series},
        "hour", None, {"sum"},
    )
    assert series not in rows


SUPPLY = {
    "ean": EAN_E, "id": "E_Totaal_Tarief_Levering", "tariff_type": "OFFPEAK", "unit_of_measure": "PER_UNIT",
    "use_for_feed_in": "NO", "price_ex": 0.20, "tax": 0.05,
}


async def cost_rows(hass: HomeAssistant) -> list[tuple[float, float]]:
    """Return the cost and the running total of each hour."""
    await async_wait_recording_done(hass)
    series = SERIES.replace("consumption", "cost")
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, dt_util.utcnow() - timedelta(days=200), None, {series},
        "hour", None, {"state", "sum"},
    )
    return [(row["state"], row["sum"]) for row in rows.get(series, [])]


async def test_the_cost_of_older_and_new_hours(
    recorder_mock, hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock,
    config_entry: MockConfigEntry,
) -> None:
    mock_client.meter.p4_readings = answers({100: 1000, 1: 2000})
    mock_client.tariffs.get = AsyncMock(return_value=MGWTariffsResponse.from_api({"tariffs": [SUPPLY]}))
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    rows = await cost_rows(hass)
    assert (len(rows), rows[0], rows[-1]) == (48, (0.25, 0.25), (0.5, 18.0))
    # The older usage is read once for both series, next to the read of the poll.
    assert mock_client.meter.p4_readings.await_count == 2

    # ENGIE corrects yesterday, and the total before it stays.
    mock_client.meter.p4_readings = answers({100: 1000, 1: 1000})
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    rows = await cost_rows(hass)
    assert (len(rows), rows[0], rows[-1]) == (48, (0.25, 0.25), (0.25, 12.0))


async def test_no_cost_without_a_complete_rate(
    recorder_mock, hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock,
    config_entry: MockConfigEntry,
) -> None:
    mock_client.meter.p4_readings = answers({1: 1000})
    tax_only = {**SUPPLY, "id": "E_Tarief_Energiebelasting"}
    mock_client.tariffs.get = AsyncMock(return_value=MGWTariffsResponse.from_api({"tariffs": [tax_only]}))
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert await cost_rows(hass) == []
    assert await daily_change(hass) == [24.0, 24.0, 24]


async def test_an_hour_that_arrives_late_at_the_start_of_the_window(
    recorder_mock, hass: HomeAssistant,
) -> None:
    """The total before the window comes from the last row before it, not from 0."""
    first = dt_util.start_of_local_day() - timedelta(days=5)
    series = "engie_nl:electricity_1_cost"
    metadata = {
        "source": DOMAIN, "statistic_id": series, "name": "x", "unit_of_measurement": "EUR",
        "has_sum": True, "mean_type": StatisticMeanType.NONE, "unit_class": None,
    }
    rows = [(0, 1.0, 1.0), (1, 1.0, 2.0), (4, 1.0, 3.0)]
    async_add_external_statistics(hass, metadata, [
        StatisticData(start=dt_util.as_utc(first + timedelta(hours=h)), state=state, sum=total)
        for h, state, total in rows
    ])
    await async_wait_recording_done(hass)
    assert await _sum_before(hass, series, first + timedelta(hours=1)) == 1.0
    assert await _sum_before(hass, series, first + timedelta(hours=2)) == 2.0
    assert await _sum_before(hass, series, first - timedelta(hours=2)) == 0
    assert await _sum_before(hass, series, first + timedelta(days=3)) == 3.0
    assert await _sum_before(hass, "engie_nl:other", first) is None


@pytest.mark.parametrize(("eligible", "disabled"), [(True, False), (False, True)])
async def test_happy_hours_calendar(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry,
    eligible: bool, disabled: bool,
) -> None:
    start = dt_util.utcnow().replace(microsecond=0) + timedelta(hours=2)
    mock_client.happy_hour.hours = AsyncMock(return_value=HappyHoursResponse.from_api({
        "eligible": eligible, "discount_percentage": 50, "discount_threshold": 0,
        "happy_hours": [
            {"start_date": start.isoformat(), "end_date": (start + timedelta(hours=1)).isoformat()},
            {"start_date": start.isoformat(), "end_date": None},
        ]}))
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("calendar", DOMAIN, f"account_{CUSTOMER}_happy_hours")
    assert (registry.async_get(entity_id).disabled_by is not None) is disabled
    if disabled:
        return
    result = await hass.services.async_call(
        "calendar", "get_events",
        {"entity_id": entity_id, "start_date_time": dt_util.now(), "end_date_time": dt_util.now() + timedelta(days=1)},
        blocking=True, return_response=True,
    )
    (event,) = result[entity_id]["events"]
    assert event["summary"] == "ENGIE Happy Hour" and event["description"] == "50% discount"
