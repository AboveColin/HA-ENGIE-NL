"""The ENGIE Energie NL integration.

Reads a Mijn ENGIE account through the same gateway the ENGIE app uses. The
config entry holds only the Okta token pair; the password is used once in the
config flow and never stored. When the client refreshes the pair, the entry is
updated so a restart continues where it left off.
"""

from __future__ import annotations

import logging
from datetime import datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_change

from engie_nl import EngieClient, OktaAuth, TokenSet

from .const import CONF_TOKENS, DOMAIN, MANUFACTURER
from .coordinator import EngieCoordinator
from .statistics import async_import_hourly_usage

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.CALENDAR, Platform.SENSOR]

type EngieConfigEntry = ConfigEntry[EngieCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: EngieConfigEntry) -> bool:
    """Set up ENGIE from a config entry."""
    stored = entry.data.get(CONF_TOKENS)
    if not isinstance(stored, dict) or not stored.get("access_token"):
        raise ConfigEntryAuthFailed("no stored ENGIE session; log in again")
    tokens = TokenSet.from_dict(stored)

    session = async_get_clientsession(hass)
    auth = OktaAuth(session=session)

    @callback
    def _tokens_updated(new: TokenSet) -> None:
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_TOKENS: new.to_dict()})

    client = EngieClient(tokens, auth=auth, session=session, on_tokens_updated=_tokens_updated)
    coordinator = EngieCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator

    # The metering-point devices point at the account with via_device, and HA
    # requires the target to exist before the first entity references it.
    customer_id = coordinator.data.user.customer_id or entry.entry_id
    account_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"account_{customer_id}")},
        name=f"ENGIE {customer_id}",
        manufacturer=MANUFACTURER,
        model="Mijn ENGIE account",
        configuration_url="https://mijn.engie.nl",
    )
    coordinator.account_device_id = account_device.id

    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def _import_hourly_usage() -> None:
        if coordinator.last_update_success and coordinator.data.fetched_at != imported_at.get("last"):
            imported_at["last"] = coordinator.data.fetched_at
            entry.async_create_task(
                hass, async_import_hourly_usage(hass, coordinator), "engie_nl hourly usage"
            )

    imported_at: dict[str, datetime] = {}
    entry.async_on_unload(coordinator.async_add_listener(_import_hourly_usage))
    _import_hourly_usage()

    if coordinator.include_day_ahead:
        # A new price starts on the hour, and the poll runs at another minute.
        @callback
        def _show_price_of_new_hour(_now: datetime) -> None:
            coordinator.async_update_listeners()

        entry.async_on_unload(
            async_track_time_change(hass, _show_price_of_new_hour, minute=0, second=0)
        )
    return True


async def _async_entry_updated(hass: HomeAssistant, entry: EngieConfigEntry) -> None:
    """Rebuild the coordinator when the options changed.

    Home Assistant also calls this when a refreshed token is saved, about once
    an hour. The running client already holds that token, and a reload would
    make every sensor unavailable for a moment.
    """
    if dict(entry.options) != entry.runtime_data.options_in_use:
        await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: EngieConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


__all__ = ["DOMAIN", "EngieConfigEntry", "async_setup_entry", "async_unload_entry"]
