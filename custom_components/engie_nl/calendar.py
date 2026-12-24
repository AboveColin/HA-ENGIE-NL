"""ENGIE's Happy Hours as a calendar."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import EngieConfigEntry
from .coordinator import EngieCoordinator, EngieData
from .entity import EngieAccountEntity


def happy_hour_events(data: EngieData) -> list[CalendarEvent]:
    """Return the announced Happy Hours, oldest first."""
    if data.happy_hours is None:
        return []
    discount = data.happy_hours.discount_percentage
    description = f"{discount}% discount" if discount else None
    events = [
        CalendarEvent(
            start=dt_util.as_local(hour.start_date),
            end=dt_util.as_local(hour.end_date),
            summary="ENGIE Happy Hour",
            description=description,
        )
        for hour in data.happy_hours.happy_hours
        if hour.start_date and hour.end_date and hour.start_date < hour.end_date
    ]
    return sorted(events, key=lambda event: event.start)


async def async_setup_entry(
    hass: HomeAssistant, entry: EngieConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add the calendar of the account."""
    async_add_entities([EngieHappyHourCalendar(entry.runtime_data, entry.entry_id)])


class EngieHappyHourCalendar(EngieAccountEntity, CalendarEntity):
    """The announced Happy Hours."""

    _attr_translation_key = "happy_hours"

    def __init__(self, coordinator: EngieCoordinator, entry_id: str) -> None:
        super().__init__(coordinator, entry_id, "happy_hours")
        happy_hours = coordinator.data.happy_hours
        # ENGIE offers this on some contracts only.
        self._attr_entity_registry_enabled_default = bool(happy_hours and happy_hours.eligible)

    @property
    def event(self) -> CalendarEvent | None:
        """The current Happy Hour, or the next one."""
        now = dt_util.now()
        return next((e for e in happy_hour_events(self.coordinator.data) if e.end > now), None)

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Return the Happy Hours in a period."""
        return [
            e for e in happy_hour_events(self.coordinator.data)
            if e.end > start_date and e.start < end_date
        ]
