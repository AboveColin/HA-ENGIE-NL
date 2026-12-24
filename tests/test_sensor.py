"""Setup, entities and their values, token persistence, and diagnostics redaction."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from engie_nl import DayAheadPrice, EnergyType, EngieApiError, EngieAuthError, TokenSet

from custom_components.engie_nl.const import CONF_TOKENS, DOMAIN
from custom_components.engie_nl.diagnostics import async_get_config_entry_diagnostics
from tests.conftest import CUSTOMER, EAN_E, EAN_G


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_entities_and_values(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED

    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, config_entry.entry_id)
    # electricity sensors: 4 readings + 2 last-day + 2 this-month + date + 3 tariffs + standing
    # charge + product = 14. Gas: reading + last-day + this-month + date + tariff + standing
    # charge + product = 7. Account sensors with day-ahead off: 10. Binary: 3
    # per EAN plus 1 on the account = 7. One calendar.
    # Total 39.
    assert len(entries) == 39

    def state_of(unique_id: str) -> str:
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
        assert entity_id, unique_id
        state = hass.states.get(entity_id)
        assert state is not None, entity_id
        return state.state

    assert state_of(f"{EAN_E}_reading_normal") == "12000"
    assert state_of(f"{EAN_E}_reading_low") == "9000"
    assert state_of(f"{EAN_E}_reading_return_normal") == "3000"
    assert state_of(f"{EAN_E}_reading_return_low") == "1000"
    assert state_of(f"{EAN_E}_consumption_last_day") == "6.0"
    assert state_of(f"{EAN_E}_return_last_day") == "1.2"
    assert state_of(f"{EAN_E}_consumption_this_month") == "175.0"  # no hour of this month, so ENGIE's total
    assert state_of(f"{EAN_E}_return_this_month") == "12.0"
    assert state_of(f"{EAN_G}_consumption_this_month_gas") == "45.0"
    assert state_of(f"{EAN_E}_last_reading_date") == "2026-09-07"
    assert state_of(f"{EAN_G}_reading_gas") == "700"
    assert state_of(f"{EAN_G}_consumption_last_day_gas") == "11.64"
    assert state_of(f"account_{CUSTOMER}_prepayment_current") == "187.0"
    assert state_of(f"account_{CUSTOMER}_prepayment_advice") == "195.5"
    assert state_of(f"account_{CUSTOMER}_estimated_year_total") == "2244.0"
    assert state_of(f"account_{CUSTOMER}_open_amount") == "-187.0"
    assert state_of(f"account_{CUSTOMER}_last_transaction") == "-187.0"

    entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{EAN_E}_consumption_last_day")
    attrs = hass.states.get(entity_id).attributes
    assert attrs["date"] == "2026-09-06"
    assert attrs["normal"] == 4.0 and attrs["low"] == 2.0

    devices = {
        identifier: device
        for device in dr.async_entries_for_config_entry(dr.async_get(hass), config_entry.entry_id)
        for _, identifier in device.identifiers
    }
    e_device = devices[EAN_E]
    assert e_device.name == f"ENGIE Elektriciteit {EAN_E[-4:]}"
    account = devices[f"account_{CUSTOMER}"]
    assert e_device.via_device_id == account.id

    # One call per endpoint per poll, with every EAN in one request.
    mock_client.get_consumptions.assert_awaited_once()
    assert list(mock_client.get_consumptions.await_args.args[0]) == [EAN_E, EAN_G]
    mock_client.get_estimations.assert_awaited_once()
    assert mock_client.get_estimations.await_args.kwargs["amount"] == 187
    mock_client.get_day_ahead_prices.assert_not_awaited()


async def test_day_ahead_sensors_only_when_enabled(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=CUSTOMER, title="x",
        data={"username": "u", "customer_id": CUSTOMER, CONF_TOKENS: TokenSet("a", "r", 9_999_999_999.0).to_dict()},
        options={"include_day_ahead": True},
    )
    await _setup(hass, entry)
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("sensor", DOMAIN, f"account_{CUSTOMER}_day_ahead_electricity")
    assert mock_client.get_day_ahead_prices.await_count == 2


async def test_gas_price_is_asked_for_with_a_window_that_holds_the_whole_gas_day(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock
) -> None:
    """The gateway leaves out a price that ends after the requested window (#4)."""

    async def prices_within(energy_type, *, start=None, end=None):
        if energy_type != EnergyType.GAS:
            return []
        first = dt_util.start_of_local_day() - timedelta(days=3)
        gas_days = [first + timedelta(days=i, hours=6) for i in range(6)]
        opened = dt_util.start_of_local_day(start or dt_util.now().date())
        closed = dt_util.start_of_local_day(end or dt_util.now().date() + timedelta(days=1))
        return [
            DayAheadPrice(start=d, end=d + timedelta(days=1), price=1.63, price_ex=1.35, energy_type="GAS")
            for d in gas_days if d >= opened and d + timedelta(days=1) <= closed
        ]

    mock_client.get_day_ahead_prices.side_effect = prices_within
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=CUSTOMER, title="x",
        data={"username": "u", "customer_id": CUSTOMER, CONF_TOKENS: TokenSet("a", "r", 9_999_999_999.0).to_dict()},
        options={"include_day_ahead": True},
    )
    await _setup(hass, entry)
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"account_{CUSTOMER}_day_ahead_gas")
    assert hass.states.get(entity_id).state == "1.63"


async def test_a_saved_token_does_not_reload_but_an_option_does(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    coordinator = config_entry.runtime_data

    new_tokens = TokenSet("a2", "r2", 9_999_999_999.0).to_dict()
    hass.config_entries.async_update_entry(config_entry, data={**config_entry.data, CONF_TOKENS: new_tokens})
    await hass.async_block_till_done()
    assert config_entry.runtime_data is coordinator

    hass.config_entries.async_update_entry(config_entry, options={"include_day_ahead": True})
    await hass.async_block_till_done()
    assert config_entry.runtime_data is not coordinator
    assert config_entry.runtime_data.include_day_ahead is True


async def test_extras_failure_keeps_energy_sensors(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    mock_client.get_estimations.side_effect = EngieApiError("boom", status=500)
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    registry = er.async_get(hass)
    reading = hass.states.get(registry.async_get_entity_id("sensor", DOMAIN, f"{EAN_E}_reading_normal"))
    assert reading.state == "12000"
    advice = hass.states.get(registry.async_get_entity_id("sensor", DOMAIN, f"account_{CUSTOMER}_prepayment_advice"))
    assert advice.state == "unknown"


async def test_auth_error_triggers_reauth(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    mock_client.get_user.side_effect = EngieAuthError("expired")
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flows and flows[0]["context"]["source"] == "reauth"


async def test_refreshed_tokens_are_persisted(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    # The client calls back with the new pair; the entry must hold it afterwards.
    from custom_components.engie_nl import EngieClient  # noqa: PLC0415  (patched constructor)

    callback = EngieClient.call_args.kwargs["on_tokens_updated"]
    callback(TokenSet(access_token="fresh", refresh_token="fresh-r", expires_at=9_999_999_999.0))
    await hass.async_block_till_done()
    assert config_entry.data[CONF_TOKENS]["access_token"] == "fresh"


async def test_diagnostics_redact(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    text = str(diag)
    assert "okta-access" not in text and "okta-refresh" not in text
    assert CUSTOMER not in text
    assert EAN_E not in text and EAN_G not in text
    assert "klant@example.com" not in text
    assert "Straat" not in text
    assert diag["coordinator"]["last_update_success"] is True
    assert diag["eans"]["ean_0"]["energy"] == "electricity"


async def test_unload(hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry) -> None:
    await _setup(hass, config_entry)
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.NOT_LOADED


async def test_contract_tariffs_are_grouped_per_ean(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """The grouping of GET /api/v1/tariffs is unverified, so pin it to a fixture.

    The fixture uses the signed ENGIE Opgewekt rates. If ENGIE's real response
    groups differently, this test still passes and the live values will be
    wrong, which is why the components are published as attributes too.
    """
    await _setup(hass, config_entry)
    registry = er.async_get(hass)

    def state_of(unique_id: str) -> str:
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
        assert entity_id, unique_id
        state = hass.states.get(entity_id)
        assert state
        return state.state

    assert float(state_of(f"{EAN_E}_tariff_normal")) == pytest.approx(0.27575)
    assert float(state_of(f"{EAN_E}_tariff_low")) == pytest.approx(0.24575)
    assert float(state_of(f"{EAN_E}_tariff_feed_in")) == pytest.approx(0.05)
    assert float(state_of(f"{EAN_E}_standing_charge")) == pytest.approx(0.36838)
    assert float(state_of(f"{EAN_G}_tariff_gas")) == pytest.approx(1.50364)
    assert float(state_of(f"{EAN_G}_standing_charge")) == pytest.approx(0.23578)
    assert state_of(f"{EAN_E}_product") == "ENGIE Opgewekt"


async def test_delivering_reflects_has_data(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """has_data is what the gateway checks before it answers any data endpoint."""
    await _setup(hass, config_entry)
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("binary_sensor", DOMAIN, f"{EAN_E}_delivering")
    assert entity_id
    state = hass.states.get(entity_id)
    assert state and state.state == "on"
    assert state.attributes["product"] == "ENGIE Opgewekt"


async def test_diagnostics_redact_the_welcome_name_and_the_house(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Neither is caught by a token-shaped key name, so both are listed explicitly."""
    await _setup(hass, config_entry)
    payload = await async_get_config_entry_diagnostics(hass, config_entry)
    text = str(payload)
    assert "Goedenavond" not in text
    assert "Etagewoning" not in text
    assert "1935" not in text
    assert payload["welcome"]["message"] == "**REDACTED**"
    assert payload["house"] == {"fetched": True}
    # The weather alongside it is not personal and stays readable.
    assert payload["welcome"]["meteorological_context"]["weather_description"] == "RAINY"


async def test_diagnostics_redact_the_account_payload_fields(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Eleven keys a real /user body carries and the model never parses.

    They reach the dump through raw, so a key name is the only thing that can
    stop them, and the dump is what a user pastes into a public issue.
    """
    await _setup(hass, config_entry)
    payload = await async_get_config_entry_diagnostics(hass, config_entry)
    text = str(payload)
    for value in (
        "Testpersoon",  # display_name spells the surname out
        "INCASSO", "0600000000", "EXT-0000001", "E1A",
        "1111", "2222", "3333", "4444", "5555",  # the sjv_* fingerprint
    ):
        assert value not in text, value
    # "V" for gender is a single letter, so read the key, not the text.
    assert payload["user"]["gender"] == "**REDACTED**"
    assert payload["user"]["payment_method"] == "**REDACTED**"
    assert payload["documents"][0]["display_name"] == "**REDACTED**"
    point = payload["eans"]["ean_0"]["point"]
    assert point["profile_category"] == "**REDACTED**"
    assert point["sjv_normal"] == "**REDACTED**"

    # The netbeheerder is a public company and the field a failing connection
    # is debugged from, so it stays readable.
    assert point["grid_owner_name"] == "Netbeheerder Test"
    assert point["grid_owner_ean"] == "8700000000001"


async def test_a_failed_list_read_is_unknown_and_an_empty_one_is_zero(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A dead endpoint must not read as "0 outages" and "no problem".

    outages, documents and monthly_reports all carry state_class MEASUREMENT,
    so a 0 from a failed read is averaged into the statistics and drags the
    minimum down. The outage binary sensor is device_class PROBLEM, where an
    off is an active all-clear. /mer_periods answers [] on this account, which
    is a real count of nothing and has to stay a 0.
    """
    mock_client.get_outages.side_effect = EngieApiError("boom", status=500)
    mock_client.get_documents.side_effect = EngieApiError("boom", status=500)
    await _setup(hass, config_entry)
    registry = er.async_get(hass)

    def state_of(platform: str, unique_id: str) -> str:
        entity_id = registry.async_get_entity_id(platform, DOMAIN, unique_id)
        assert entity_id, unique_id
        state = hass.states.get(entity_id)
        assert state is not None, entity_id
        return state.state

    assert state_of("sensor", f"account_{CUSTOMER}_outages") == "unknown"
    assert state_of("sensor", f"account_{CUSTOMER}_documents") == "unknown"
    assert state_of("binary_sensor", f"account_{CUSTOMER}_outage") == "unknown"
    assert state_of("sensor", f"account_{CUSTOMER}_monthly_reports") == "0"

    # A dump has to show which endpoint was silent, not an account that owns
    # no documents.
    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diag["documents"] is None and diag["outages"] is None
    assert diag["mer_periods"] == []


async def test_a_successful_empty_read_still_counts_zero(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """The other half of the distinction: [] from a 200 is a 0, not unknown."""
    mock_client.get_outages.return_value = []
    mock_client.get_documents.return_value = []
    await _setup(hass, config_entry)
    registry = er.async_get(hass)

    def state_of(platform: str, unique_id: str) -> str:
        entity_id = registry.async_get_entity_id(platform, DOMAIN, unique_id)
        assert entity_id, unique_id
        state = hass.states.get(entity_id)
        assert state is not None, entity_id
        return state.state

    assert state_of("sensor", f"account_{CUSTOMER}_outages") == "0"
    assert state_of("sensor", f"account_{CUSTOMER}_documents") == "0"
    assert state_of("binary_sensor", f"account_{CUSTOMER}_outage") == "off"


async def test_every_entity_renders_its_state_and_attributes(
    hass: HomeAssistant, mock_auth: MagicMock, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Touch every entity the way Home Assistant does when it writes state.

    A description that reads a field the model does not have raises only when
    the attributes are rendered, which no per-sensor assertion reaches. This
    caught OutageMessage.message, a field the fixture supplied and the model
    silently dropped, so the count assertion passed while the live entity
    failed to be added at all.
    """
    await _setup(hass, config_entry)
    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, config_entry.entry_id)
    assert entries

    for entry in entries:
        if entry.disabled_by is not None:
            continue
        state = hass.states.get(entry.entity_id)
        assert state is not None, f"{entry.entity_id} produced no state"
        assert state.state != "unavailable", f"{entry.entity_id} is unavailable"
