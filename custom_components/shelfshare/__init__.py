from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import config_validation as cv

from .api import account_unique_id
from .const import (
    ATTR_DECISION,
    ATTR_ENTRY_ID,
    ATTR_NOTIFICATION_ID,
    ATTR_NOTIFICATION_TYPE,
    ATTR_RELATED_ID,
    ATTR_REMINDER_ID,
    CONF_ACCOUNT_ID,
    CONF_BASE_URL,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    PLATFORMS,
    SERVICE_ACKNOWLEDGE_CALENDAR_REMINDER,
    SERVICE_ACKNOWLEDGE_LENDING_REMINDER,
    SERVICE_ACKNOWLEDGE_EVENT_ALERT,
    SERVICE_CALENDAR_REMINDER_DETAILS,
    SERVICE_COMPLETE_NOTIFICATION,
    SERVICE_GET_DIAGNOSTICS,
    SERVICE_GAME_TABLE,
    SERVICE_EVENT_ALERT_DETAILS,
    SERVICE_LENDING_REMINDER_DETAILS,
    SERVICE_MARK_NOTIFICATION_READ,
    SERVICE_REFRESH_NOW,
    SERVICE_RUN_NOTIFICATION_ACTION,
)
from .coordinator import ShelfShareCoordinator
from .lending_reminders import LendingReminders
from .event_alerts import EventAlerts
from .game_table import GameTables


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = ShelfShareCoordinator(hass=hass, entry=entry)
    await coordinator.async_config_entry_first_refresh()

    account_id = coordinator.data["user"]["id"]
    if entry.data.get(CONF_ACCOUNT_ID) and entry.data[CONF_ACCOUNT_ID] != account_id:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="wrong_account"
        )
    unique_id = account_unique_id(entry.data[CONF_BASE_URL], account_id)
    if any(
        other.entry_id != entry.entry_id and other.unique_id == unique_id
        for other in hass.config_entries.async_entries(DOMAIN)
    ):
        raise ConfigEntryError(
            translation_domain=DOMAIN, translation_key="already_configured"
        )
    hass.config_entries.async_update_entry(
        entry, unique_id=unique_id, data={**entry.data, CONF_ACCOUNT_ID: account_id}
    )

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = coordinator

    if not hass.services.has_service(DOMAIN, SERVICE_MARK_NOTIFICATION_READ):
        _register_services(hass)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.game_tables = GameTables(hass, coordinator)
    await coordinator.game_tables.async_setup()
    if coordinator.data.get("event_observations_version") == 1 and coordinator.calendar_coordinator:
        alerts = EventAlerts(hass, coordinator, coordinator.calendar_coordinator)
        coordinator.event_alerts = alerts
        await alerts.async_setup()
    if coordinator.data.get("lending_reminders_version") == 1:
        reminders = LendingReminders(hass, coordinator)
        coordinator.lending_reminders = reminders
        await reminders.lending.async_refresh()
        await reminders.async_setup()

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if coordinator is not None and int(
        coordinator.update_interval.total_seconds()
    ) != int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)):
        await hass.config_entries.async_reload(entry.entry_id)
    elif coordinator is not None:
        if coordinator.calendar_reminders is not None:
            coordinator.calendar_reminders.async_reconcile()
        if coordinator.lending_reminders is not None:
            coordinator.lending_reminders.async_reconcile()
            await coordinator.lending_reminders.lending.async_request_refresh()
        if coordinator.event_alerts is not None:
            coordinator.event_alerts.async_reconcile()
            await coordinator.event_alerts.observations.async_request_refresh()


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok


def _resolve_coordinator(
    hass: HomeAssistant, entry_id: str | None
) -> ShelfShareCoordinator:
    entries: dict[str, ShelfShareCoordinator] = hass.data.get(DOMAIN, {})
    if not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_loaded"
        )

    if entry_id:
        coordinator = entries.get(entry_id)
        if coordinator is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="not_loaded"
            )
        return coordinator

    if len(entries) != 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="select_account"
        )
    return next(iter(entries.values()))


def _register_services(hass: HomeAssistant) -> None:
    async def _check_private_action(call: ServiceCall) -> None:
        if (user_id := call.context.user_id) is not None:
            user = await hass.auth.async_get_user(user_id)
            if user is None or not user.is_admin:
                raise Unauthorized(context=call.context)

    async def _reminders_for_call(call: ServiceCall, *, source: str = "calendar"):
        await _check_private_action(call)
        coordinator = _resolve_coordinator(hass, call.data[ATTR_ENTRY_ID])
        reminders = {
            "calendar": coordinator.calendar_reminders,
            "lending": coordinator.lending_reminders,
            "event": coordinator.event_alerts,
        }[source]
        if reminders is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="reminder_unavailable"
            )
        return reminders

    async def _calendar_reminder_details(call: ServiceCall) -> dict[str, Any]:
        reminders = await _reminders_for_call(call)
        return await reminders.async_details(call.data[ATTR_REMINDER_ID])

    async def _acknowledge_calendar_reminder(call: ServiceCall) -> None:
        reminders = await _reminders_for_call(call)
        await reminders.async_acknowledge(call.data[ATTR_REMINDER_ID])

    async def _lending_reminder_details(call: ServiceCall) -> dict[str, Any]:
        reminders = await _reminders_for_call(call, source="lending")
        return await reminders.async_details(call.data[ATTR_REMINDER_ID])

    async def _acknowledge_lending_reminder(call: ServiceCall) -> None:
        reminders = await _reminders_for_call(call, source="lending")
        await reminders.async_acknowledge(call.data[ATTR_REMINDER_ID])

    async def _event_alert_details(call: ServiceCall) -> dict[str, Any]:
        reminders = await _reminders_for_call(call, source="event")
        return await reminders.async_details(call.data[ATTR_REMINDER_ID])

    async def _acknowledge_event_alert(call: ServiceCall) -> None:
        reminders = await _reminders_for_call(call, source="event")
        await reminders.async_acknowledge(call.data[ATTR_REMINDER_ID])

    async def _game_table(call: ServiceCall) -> dict[str, Any]:
        values = dict(call.data)
        command = values.pop("command")
        if command != "show":
            await _check_private_action(call)
        coordinator = _resolve_coordinator(hass, values.pop(ATTR_ENTRY_ID, None))
        required = {"pick": {"players", "max_minutes"}, "select": {"table", "game_id", "game_name"},
                    "agenda": set(), "rules_result": {"request_id"}}
        if coordinator.game_tables is None or not required.get(command, {"table"}) <= values.keys():
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="table_command_unavailable")
        return await coordinator.game_tables.async_command(command, values)

    reminder_schema = vol.Schema({
        vol.Required(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_REMINDER_ID): cv.string,
    })
    hass.services.async_register(
        DOMAIN,
        SERVICE_CALENDAR_REMINDER_DETAILS,
        _calendar_reminder_details,
        schema=reminder_schema,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_ACKNOWLEDGE_CALENDAR_REMINDER,
        _acknowledge_calendar_reminder,
        schema=reminder_schema,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_LENDING_REMINDER_DETAILS, _lending_reminder_details,
        schema=reminder_schema, supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_ACKNOWLEDGE_LENDING_REMINDER, _acknowledge_lending_reminder,
        schema=reminder_schema,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_EVENT_ALERT_DETAILS, _event_alert_details,
        schema=reminder_schema, supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_ACKNOWLEDGE_EVENT_ALERT, _acknowledge_event_alert,
        schema=reminder_schema,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_GAME_TABLE, _game_table, supports_response=SupportsResponse.OPTIONAL,
        schema=vol.Schema({
            vol.Optional(ATTR_ENTRY_ID): cv.string,
            vol.Required("command"): vol.In(("pick", "show", "select", "load_kit", "find", "start", "end", "review", "discard_review", "agenda", "ask_rules", "rules_result")),
            vol.Optional("table"): cv.slug,
            vol.Optional("game_id"): vol.All(cv.string, vol.Length(min=1, max=64)),
            vol.Optional("game_name"): vol.All(cv.string, vol.Length(min=1, max=300)),
            vol.Optional("shelf"): cv.string,
            vol.Optional("copy_tag"): vol.All(cv.string, vol.Length(min=1, max=200)),
            vol.Optional("players"): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
            vol.Optional("max_minutes"): vol.All(vol.Coerce(int), vol.Range(min=5, max=1440)),
            vol.Optional("max_complexity"): vol.All(vol.Coerce(float), vol.Range(min=1, max=5)),
            vol.Optional("title"): vol.All(cv.string, vol.Length(max=200)),
            vol.Optional("usernames"): vol.All([cv.string], vol.Length(max=12)),
            vol.Optional("owned_by"): cv.string,
            vol.Optional("with_packing"): cv.boolean,
            vol.Optional("request_id"): cv.string,
            vol.Optional("review_id"): cv.string,
            vol.Optional("question"): vol.All(cv.string, vol.Length(min=1, max=1000)),
            vol.Optional("question_id"): vol.All(cv.string, vol.Length(min=1, max=80)),
            vol.Optional("locale"): vol.In(("en", "bg", "de", "es", "fr")),
        }),
    )

    async def _get_diagnostics(call: ServiceCall) -> dict[str, Any]:
        coordinator = _resolve_coordinator(hass, call.data.get(ATTR_ENTRY_ID))
        return await coordinator.async_get_diagnostics()

    async def _refresh_now(call: ServiceCall) -> None:
        coordinator = _resolve_coordinator(hass, call.data.get(ATTR_ENTRY_ID))
        await coordinator.async_request_refresh()
        if coordinator.calendar_coordinator is not None:
            await coordinator.calendar_coordinator.async_request_refresh()
        if coordinator.lending_reminders is not None:
            await coordinator.lending_reminders.lending.async_request_refresh()
        if coordinator.event_alerts is not None:
            await coordinator.event_alerts.observations.async_request_refresh()

    async def _mark_notification_read(call: ServiceCall) -> None:
        coordinator = _resolve_coordinator(hass, call.data.get(ATTR_ENTRY_ID))
        await coordinator.async_run_action(
            {
                "action": "mark_notification_read",
                "notificationId": call.data[ATTR_NOTIFICATION_ID],
            }
        )
        await coordinator.async_request_refresh()

    async def _complete_notification(call: ServiceCall) -> None:
        coordinator = _resolve_coordinator(hass, call.data.get(ATTR_ENTRY_ID))
        await coordinator.async_run_action(
            {
                "action": "complete_notification",
                "notificationId": call.data[ATTR_NOTIFICATION_ID],
            }
        )
        await coordinator.async_request_refresh()

    async def _run_notification_action(call: ServiceCall) -> dict[str, Any]:
        coordinator = _resolve_coordinator(hass, call.data.get(ATTR_ENTRY_ID))

        payload: dict[str, Any] = {
            "action": "notification_action",
            "decision": call.data.get(ATTR_DECISION, "view"),
            "payload": {
                "notificationId": call.data[ATTR_NOTIFICATION_ID],
                "type": call.data[ATTR_NOTIFICATION_TYPE],
                "relatedId": call.data[ATTR_RELATED_ID],
            },
        }
        result = await coordinator.async_run_action(payload)
        await coordinator.async_request_refresh()
        return result

    hass.services.async_register(
        DOMAIN,
        SERVICE_REFRESH_NOW,
        _refresh_now,
        schema=vol.Schema(
            {
                vol.Optional(ATTR_ENTRY_ID): cv.string,
            }
        ),
    )

    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_DIAGNOSTICS,
        _get_diagnostics,
        schema=vol.Schema(
            {
                vol.Optional(ATTR_ENTRY_ID): cv.string,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )

    hass.services.async_register(
        DOMAIN,
        SERVICE_MARK_NOTIFICATION_READ,
        _mark_notification_read,
        schema=vol.Schema(
            {
                vol.Optional(ATTR_ENTRY_ID): cv.string,
                vol.Required(ATTR_NOTIFICATION_ID): vol.Coerce(int),
            }
        ),
    )

    hass.services.async_register(
        DOMAIN,
        SERVICE_COMPLETE_NOTIFICATION,
        _complete_notification,
        schema=vol.Schema(
            {
                vol.Optional(ATTR_ENTRY_ID): cv.string,
                vol.Required(ATTR_NOTIFICATION_ID): vol.Coerce(int),
            }
        ),
    )

    hass.services.async_register(
        DOMAIN,
        SERVICE_RUN_NOTIFICATION_ACTION,
        _run_notification_action,
        supports_response=SupportsResponse.OPTIONAL,
        schema=vol.Schema(
            {
                vol.Optional(ATTR_ENTRY_ID): cv.string,
                vol.Required(ATTR_NOTIFICATION_ID): vol.Coerce(int),
                vol.Required(ATTR_NOTIFICATION_TYPE): cv.string,
                vol.Required(ATTR_RELATED_ID): cv.string,
                vol.Optional(ATTR_DECISION, default="view"): vol.In(["snooze", "view"]),
            }
        ),
    )
