"""Per-account calendar reminders and durable delivery acknowledgements."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    CONF_REMINDER_DEFAULT,
    CONF_REMINDER_OVERRIDES,
    DOMAIN,
    EVENT_REMINDER_DUE,
    REMINDER_OFF,
)

if TYPE_CHECKING:
    from .calendar import CalendarDate, ShelfShareCalendarCoordinator

_RETRY_DELAY = timedelta(minutes=5)
_START_GRACE = timedelta(seconds=60)


@dataclass(frozen=True)
class ScheduledReminder:
    key: str
    due: datetime
    expires: datetime


class Reminders:
    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        source: DataUpdateCoordinator,
        event_type: str,
        storage_key: str,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.source = source
        self._event_type = event_type
        self._store = Store[list[str]](hass, 1, f"{DOMAIN}.{storage_key}.{entry.entry_id}")
        self._acknowledged: set[str] = set()
        self._attempts: dict[str, tuple[datetime, datetime]] = {}
        self._cancel_alarm: Callable[[], None] | None = None
        self._refreshing = False
        self._closed = False
        self._save_lock = asyncio.Lock()

    async def async_setup(self) -> None:
        self._acknowledged = set(await self._store.async_load() or [])
        self.entry.async_on_unload(self.source.async_add_listener(self.async_reconcile))
        self.entry.async_on_unload(self._async_close)
        self.async_reconcile()

    @callback
    def _async_close(self) -> None:
        self._closed = True
        if self._cancel_alarm:
            self._cancel_alarm()
            self._cancel_alarm = None

    def _scheduled(self) -> Iterator[ScheduledReminder]:
        raise NotImplementedError

    def _upcoming(self, now: datetime) -> Iterator[ScheduledReminder]:
        if self._closed or not self.source.last_update_success:
            return
        for item in self._scheduled():
            if item.key not in self._acknowledged and now <= item.expires:
                yield item

    def _next_attempt(self, item: ScheduledReminder) -> datetime:
        attempted_due, retry = self._attempts.get(item.key, (item.due, item.due))
        return max(item.due, retry) if attempted_due == item.due else item.due

    @callback
    def async_reconcile(self) -> None:
        if self._cancel_alarm:
            self._cancel_alarm()
            self._cancel_alarm = None
        if self._refreshing:
            return
        now = dt_util.utcnow()
        attempts = (
            (self._next_attempt(item), item.expires) for item in self._upcoming(now)
        )
        deadline = min(
            (retry for retry, expiry in attempts if retry <= expiry),
            default=None,
        )
        if deadline is not None:
            self._cancel_alarm = async_track_point_in_utc_time(
                self.hass, self._async_deliver, max(now, deadline)
            )

    async def _async_deliver(self, _now: datetime) -> None:
        self._cancel_alarm = None
        if self._closed or self._refreshing:
            return
        self._refreshing = True
        try:
            await self.source.async_refresh()
            now = dt_util.utcnow()
            for key, (_, retry) in tuple(self._attempts.items()):
                if now - retry > timedelta(days=14):
                    self._attempts.pop(key)
            for item in self._upcoming(now):
                if self._next_attempt(item) <= now:
                    remaining = item.expires - now
                    retry_delay = min(_RETRY_DELAY, max(timedelta(seconds=15), remaining / 2))
                    self._attempts[item.key] = (item.due, now + retry_delay)
                    self.hass.bus.async_fire(
                        self._event_type,
                        {"entry_id": self.entry.entry_id, "reminder_id": item.key},
                    )
        finally:
            self._refreshing = False
            self.async_reconcile()

    def _ready(self, reminder: str) -> bool:
        now = dt_util.utcnow()
        attempted = self._attempts.get(reminder)
        return attempted is not None and any(
            item.key == reminder and item.due <= now and item.due == attempted[0]
            for item in self._upcoming(now)
        )

    def _notification_id(self, reminder: str) -> str:
        return f"{DOMAIN}:{self.entry.entry_id}:{reminder}"

    async def async_acknowledge(self, reminder: str) -> None:
        async with self._save_lock:
            if reminder in self._acknowledged:
                return
            if reminder not in self._attempts:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="reminder_unavailable"
                )
            try:
                await self._store.async_save(sorted(self._acknowledged | {reminder}))
            except OSError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="reminder_save_failed"
                ) from err
            self._acknowledged.add(reminder)
            self._attempts.pop(reminder, None)
            self.async_reconcile()


class CalendarReminders(Reminders):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, calendar: ShelfShareCalendarCoordinator) -> None:
        super().__init__(hass, entry, calendar, EVENT_REMINDER_DUE, "reminders")
        self.calendar = calendar

    def _due(self, date: CalendarDate) -> datetime | None:
        options = self.entry.options
        overrides = options.get(CONF_REMINDER_OVERRIDES, {})
        inherited = overrides.get(
            f"event:{date.event_id}", options.get(CONF_REMINDER_DEFAULT, REMINDER_OFF)
        )
        minutes = overrides.get(date.key, inherited)
        return None if minutes == REMINDER_OFF else date.event.start - timedelta(minutes=minutes)

    def _scheduled(self) -> Iterator[ScheduledReminder]:
        for date in self.calendar.data or []:
            if (due := self._due(date)) is not None:
                start = date.event.start
                expires = start + _START_GRACE if due == start else start
                yield ScheduledReminder(date.key, due, expires)

    async def async_details(self, reminder: str) -> dict:
        if self._ready(reminder):
            date = next(date for date in self.calendar.data or [] if date.key == reminder)
            packing = await self.calendar.packing(date)
            if packing is not None and self._ready(reminder) and date in (self.calendar.data or []):
                return {
                    **packing,
                    "url": date.event.description,
                    "starts_at": date.event.start.isoformat(),
                    "notification_id": self._notification_id(reminder),
                }
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="reminder_unavailable"
        )
