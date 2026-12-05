"""Polling and actions with truthful health, bounded backoff and safe errors."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, TypeVar

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    ActionForbidden,
    CannotConnect,
    ConfirmationRequired,
    InvalidAuth,
    InvalidResponse,
    RateLimited,
    ShelfShareApi,
)
from .const import (
    CONF_API_KEY,
    CONF_BASE_URL,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
from .reminders import CalendarReminders

if TYPE_CHECKING:
    from .event_alerts import EventAlerts
    from .lending_reminders import LendingReminders
    from .game_table import GameTables

_LOGGER = logging.getLogger(__name__)
_Data = TypeVar("_Data")


class ShelfShareUpdateFailed(UpdateFailed, HomeAssistantError):
    """Support translated update errors on the advertised 2024.8 minimum too."""

    def __init__(self, **kwargs: Any) -> None:
        if issubclass(UpdateFailed, HomeAssistantError):
            UpdateFailed.__init__(self, **kwargs)
        else:
            HomeAssistantError.__init__(self, **kwargs)


class ShelfShareReadCoordinator(DataUpdateCoordinator[_Data]):
    """Independent polling for one companion view using the verified account."""

    def __init__(self, hass: HomeAssistant, summary: ShelfShareCoordinator, view: str) -> None:
        super().__init__(
            hass, _LOGGER, name=f"{DOMAIN}_{view}", update_interval=summary.update_interval
        )
        self.api = summary.api
        self.entry = summary.entry
        self._retry_at: datetime | None = None

    async def _read(self, fetch):
        if self._retry_at and datetime.now(UTC) < self._retry_at:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="rate_limited")
        try:
            return await fetch()
        except RateLimited as err:
            self._retry_at = datetime.now(UTC) + timedelta(seconds=err.retry_after)
            key = "rate_limited"
        except InvalidAuth:
            self.entry.async_start_reauth(self.hass)
            key = "invalid_auth"
        except InvalidResponse:
            key = "invalid_response"
        except CannotConnect:
            key = "cannot_connect"
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


class ShelfShareCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        self.calendar_coordinator: DataUpdateCoordinator | None = None
        self.calendar_reminders: CalendarReminders | None = None
        self.lending_reminders: LendingReminders | None = None
        self.event_alerts: EventAlerts | None = None
        self.game_tables: GameTables | None = None
        self.api = ShelfShareApi(
            async_get_clientsession(hass),
            entry.data[CONF_BASE_URL],
            entry.data[CONF_API_KEY],
        )
        self._last_success_at = None
        self._last_error_at = None
        self._last_error = None
        self._health = "unknown"
        self._retry_at = None
        interval = max(
            30,
            min(
                3600, int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
            ),
        )
        super().__init__(
            hass,
            logger=_LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=interval),
        )

    @property
    def api_health_status(self):
        return self._health

    def local_diagnostics(self):
        return {
            "last_update_success": self.last_update_success,
            "last_success_at": self._last_success_at,
            "last_error_at": self._last_error_at,
            "last_error": self._last_error,
            "api_health": self._health,
            "poll_interval_seconds": int(self.update_interval.total_seconds()),
        }

    def _record_error(self, key, health="degraded"):
        self._last_error = key
        self._health = health
        self._last_error_at = datetime.now(UTC).isoformat()

    async def _async_update_data(self):
        if self._retry_at and datetime.now(UTC) < self._retry_at:
            raise ShelfShareUpdateFailed(
                translation_domain=DOMAIN, translation_key="rate_limited"
            )
        try:
            data = await self.api.summary()
        except InvalidAuth as err:
            self._record_error("invalid_auth", "auth_error")
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except RateLimited as err:
            self._retry_at = datetime.now(UTC) + timedelta(seconds=err.retry_after)
            self._record_error("rate_limited", "rate_limited")
            raise ShelfShareUpdateFailed(
                translation_domain=DOMAIN, translation_key="rate_limited"
            ) from err
        except (CannotConnect, InvalidResponse) as err:
            key = (
                "invalid_response"
                if isinstance(err, InvalidResponse)
                else "cannot_connect"
            )
            self._record_error(key)
            raise ShelfShareUpdateFailed(
                translation_domain=DOMAIN, translation_key=key
            ) from err
        self._last_success_at = datetime.now(UTC).isoformat()
        self._last_error = None
        self._retry_at = None
        self._health = "ok"
        return data

    def _build_notification_action_idempotency_key(self, payload):
        material = {
            "entry_id": self.entry.entry_id,
            "action": payload.get("action"),
            "decision": payload.get("decision", "view"),
            "payload": payload.get("payload"),
        }
        return hashlib.sha256(
            json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    async def async_run_action(self, payload):
        if payload.get("action") == "notification_action":
            if payload.get("decision", "view") not in ("view", "snooze"):
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="confirmation_required"
                )
            payload = dict(payload)
            payload.setdefault(
                "idempotencyKey",
                self._build_notification_action_idempotency_key(payload),
            )
        try:
            return await self.api.action(payload)
        except ActionForbidden as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="actions_not_allowed"
            ) from err
        except ConfirmationRequired as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="confirmation_required"
            ) from err
        except InvalidAuth as err:
            self.entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except (CannotConnect, InvalidResponse, RateLimited) as err:
            key = "rate_limited" if isinstance(err, RateLimited) else "cannot_connect"
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key=key
            ) from err

    async def async_get_diagnostics(self):
        result = {"local": self.local_diagnostics()}
        try:
            server = await self.api.diagnostics()
            # Only counters, booleans and health timestamps; never return auth or payload data.
            rate_limits = server.get("rate_limits")
            health = server.get("health")
            result["server"] = {
                "rate_limits": {
                    name: {
                        k: v
                        for k, v in values.items()
                        if k
                        in {
                            "window_seconds",
                            "max_requests",
                            "recent_requests",
                            "remaining_requests",
                            "limited",
                        }
                        and type(v) in (int, bool)
                    }
                    for name, values in (
                        rate_limits.items() if isinstance(rate_limits, dict) else []
                    )
                    if name in {"summary", "action"} and isinstance(values, dict)
                },
                "health": {},
            }
            if isinstance(health, dict):
                failures = health.get("recent_failures_last_hour")
                if type(failures) is int:
                    result["server"]["health"]["recent_failures_last_hour"] = failures
                for key in ("last_summary_success_at", "last_action_success_at"):
                    value = health.get(key)
                    if value is None:
                        result["server"]["health"][key] = None
                    elif isinstance(value, str):
                        try:
                            result["server"]["health"][key] = datetime.fromisoformat(
                                value.replace("Z", "+00:00")
                            ).isoformat()
                        except ValueError:
                            pass
        except (CannotConnect, InvalidAuth, InvalidResponse, RateLimited):
            result["server"] = {"available": False}
        return result
