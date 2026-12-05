"""Track authorized Event changes across successful syncs and restarts."""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api import InvalidResponse
from .calendar import ShelfShareCalendarCoordinator, _calendar_date
from .const import CONF_EVENT_ALERTS, DOMAIN, EVENT_EVENT_ALERT_DUE
from .coordinator import ShelfShareCoordinator, ShelfShareReadCoordinator, ShelfShareUpdateFailed
from .reminders import Reminders, ScheduledReminder


def event_change(before: dict, after: dict) -> str | None:
    if before["cancelled"] != after["cancelled"]:
        return "cancelled" if after["cancelled"] else "restored"
    if not after["cancelled"]:
        if (before["starts_at"], before["ends_at"]) != (after["starts_at"], after["ends_at"]):
            return "moved"
        if before["location_name"] != after["location_name"]:
            return "venue_changed"
    return None


def observation(row: dict) -> tuple[str, dict]:
    date = _calendar_date(row)
    if type(row.get("cancelled")) is not bool:
        raise InvalidResponse
    return date.key, {
        "event_id": date.event_id,
        "occurrence_id": date.occurrence_id,
        "name": date.event.summary,
        "starts_at": date.event.start.isoformat(),
        "ends_at": date.event.end.isoformat(),
        "location_name": date.event.location,
        "cancelled": row["cancelled"],
        "url": date.event.description,
    }


class EventObservations(ShelfShareReadCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, summary: ShelfShareCoordinator, calendar: ShelfShareCalendarCoordinator) -> None:
        super().__init__(hass, summary, "event_observations")
        self.calendar = calendar
        self._store = Store[dict](hass, 1, f"{DOMAIN}.event_observations.{self.entry.entry_id}")
        self._state: dict = {}

    async def async_load(self) -> None:
        self._state = await self._store.async_load() or {}

    async def _fetch(self) -> dict:
        previous = self._state.get("dates", {})
        pending = self._state.get("pending", {})
        now = dt_util.utcnow()
        await self.calendar.async_refresh()
        if not self.calendar.last_update_success:
            raise InvalidResponse
        references = {
            key: {"event_id": date["event_id"], "occurrence_id": date["occurrence_id"]}
            for key, date in previous.items() if datetime.fromisoformat(date["ends_at"]) > now or key in pending
        }
        for date in self.calendar.data or []:
            references[date.key] = {"event_id": date.event_id, "occurrence_id": date.occurrence_id}
        rows = await self.api.event_observations(list(references.values()))
        current = dict(observation(row) for row in rows)
        if current.keys() - references.keys():
            raise InvalidResponse
        next_pending = {}
        for key, date in current.items():
            old = previous.get(key)
            if old is not None and (change := event_change(old, date)) is not None:
                next_pending[key] = {
                    "id": uuid4().hex,
                    "kind": change,
                    "observed_at": now.isoformat(),
                    "before": old,
                    "after": date,
                }
            elif key in pending and datetime.fromisoformat(pending[key]["observed_at"]) + timedelta(days=1) > now:
                next_pending[key] = pending[key]
        state = {"dates": current, "pending": next_pending}
        if state != self._state:
            await self._store.async_save(state)
            self._state = state
        return next_pending

    async def _async_update_data(self) -> dict:
        if not self.entry.options.get(CONF_EVENT_ALERTS):
            if self._state:
                await self._store.async_save({})
                self._state = {}
            return {}
        try:
            return await self._read(self._fetch)
        except HomeAssistantError as err:
            raise ShelfShareUpdateFailed(translation_domain=DOMAIN, translation_key=err.translation_key) from err


class EventAlerts(Reminders):
    def __init__(self, hass: HomeAssistant, summary: ShelfShareCoordinator, calendar: ShelfShareCalendarCoordinator) -> None:
        self.observations = EventObservations(hass, summary, calendar)
        super().__init__(hass, summary.entry, self.observations, EVENT_EVENT_ALERT_DUE, "event_alerts")

    async def async_setup(self) -> None:
        await self.observations.async_load()
        await self.observations.async_refresh()
        await super().async_setup()

    def _scheduled(self):
        if self.entry.options.get(CONF_EVENT_ALERTS):
            for item in (self.observations.data or {}).values():
                due = datetime.fromisoformat(item["observed_at"])
                yield ScheduledReminder(item["id"], due, due + timedelta(days=1))

    async def async_details(self, reminder: str) -> dict:
        if self._ready(reminder):
            await self.observations.async_refresh()
            if self._ready(reminder):
                item = next(item for item in self.observations.data.values() if item["id"] == reminder)
                before, after = item["before"], item["after"]
                return {
                    "kind": item["kind"], "title": after["name"], "url": after["url"],
                    "old_start": before["starts_at"], "starts_at": after["starts_at"],
                    "old_venue": before["location_name"], "venue": after["location_name"],
                    "notification_id": self._notification_id(reminder),
                }
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="reminder_unavailable")
