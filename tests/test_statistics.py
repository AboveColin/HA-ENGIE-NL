"""Hourly usage in the recorder, and the calendar of Happy Hours."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from engie_nl.generated import P4, HappyHoursResponse
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.engie_nl.const import DOMAIN
from custom_components.engie_nl.statistics import async_import_hourly_usage
from tests.conftest import CUSTOMER, EAN_E, EAN_G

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
