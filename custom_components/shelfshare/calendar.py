"""Read-only ShelfShare calendar with independent polling and range queries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util
from yarl import URL

from .api import InvalidResponse
from .const import DOMAIN
from .coordinator import ShelfShareCoordinator, ShelfShareReadCoordinator, ShelfShareUpdateFailed
from .reminders import CalendarReminders

@dataclass(frozen=True)
class CalendarDate:
    event_id: str
    occurrence_id: str | None
    event: CalendarEvent

    @property
    def key(self) -> str:
        return f"date:{self.occurrence_id}" if self.occurrence_id else f"event:{self.event_id}"


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    summary: ShelfShareCoordinator = hass.data[DOMAIN][entry.entry_id]
    if summary.data.get("calendar_version") != 1:
        return
    coordinator = ShelfShareCalendarCoordinator(hass, summary)
    await coordinator.async_refresh()
    summary.calendar_coordinator = coordinator
    if summary.data.get("calendar_packing_version") == 1:
        reminders = CalendarReminders(hass, entry, coordinator)
        await reminders.async_setup()
        summary.calendar_reminders = reminders
    async_add_entities([ShelfShareCalendar(coordinator, entry)])


class ShelfShareCalendarCoordinator(ShelfShareReadCoordinator[list[CalendarDate]]):
    def __init__(self, hass: HomeAssistant, summary: ShelfShareCoordinator) -> None:
        super().__init__(hass, summary, "calendar")

    async def dates(self, start: datetime, end: datetime) -> list[CalendarDate]:
        async def fetch():
            rows = await self.api.calendar(start, end)
            return sorted(
                (_calendar_date(row) for row in rows), key=lambda date: date.event.start
            )

        return await self._read(fetch)

    async def packing(self, date: CalendarDate):
        return await self._read(lambda: self.api.calendar_packing(
            date.event_id, date.occurrence_id, date.event.start
        ))

    async def _async_update_data(self) -> list[CalendarDate]:
        now = dt_util.utcnow()
        try:
            return await self.dates(now, now + timedelta(days=62))
        except HomeAssistantError as err:
            raise ShelfShareUpdateFailed(
                translation_domain=DOMAIN, translation_key=err.translation_key
            ) from err


def _calendar_date(row: dict[str, Any]) -> CalendarDate:
    try:
        start = datetime.fromisoformat(row["starts_at"])
        end = datetime.fromisoformat(row["ends_at"])
        title = row["name"]
        location = row.get("location_name")
        link = URL(row["url"])
        if (
            start.tzinfo is None
            or end.tzinfo is None
            or end <= start
            or not isinstance(title, str)
            or not title.strip()
            or (location is not None and not isinstance(location, str))
            or link.scheme != "https"
            or not link.host
            or link.user
            or link.password
        ):
            raise InvalidResponse
        event = CalendarEvent(
            start=dt_util.as_utc(start),
            end=dt_util.as_utc(end),
            summary=title,
            location=location,
            description=str(link),
            uid=row.get("occurrence_id") or row["event_id"],
        )
        return CalendarDate(row["event_id"], row.get("occurrence_id"), event)
    except (KeyError, TypeError, ValueError, HomeAssistantError) as err:
        raise InvalidResponse from err


class ShelfShareCalendar(CoordinatorEntity[ShelfShareCalendarCoordinator], CalendarEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "game_night_calendar"
    _unrecorded_attributes = frozenset({"message", "description", "location"})

    def __init__(self, coordinator: ShelfShareCalendarCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_game_night_calendar"

    @property
    def event(self) -> CalendarEvent | None:
        if not self.coordinator.last_update_success:
            return None
        now = dt_util.utcnow()
        return next(
            (date.event for date in self.coordinator.data or [] if date.event.end > now),
            None,
        )

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        return [date.event for date in await self.coordinator.dates(start_date, end_date)]
