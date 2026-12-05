"""Account-aware configuration, credential recovery and options."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import dt as dt_util

from .api import (
    CannotConnect,
    InvalidAuth,
    InvalidResponse,
    RateLimited,
    ShelfShareApi,
    account_unique_id,
)
from .const import (
    CONF_ACCOUNT_ID,
    CONF_API_KEY,
    CONF_BASE_URL,
    CONF_EVENT_ALERTS,
    CONF_LENDING_REMINDERS,
    CONF_REMINDER_DEFAULT,
    CONF_REMINDER_OVERRIDES,
    CONF_SCAN_INTERVAL,
    DEFAULT_NAME,
    DEFAULT_REMINDER_MINUTES,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    LENDING_NOTICE_TYPES,
    MAX_REMINDER_MINUTES,
    REMINDER_OFF,
)


async def _validate_input(hass, data: dict[str, Any]) -> dict[str, Any]:
    api = ShelfShareApi(
        async_get_clientsession(hass), data[CONF_BASE_URL], data[CONF_API_KEY]
    )
    payload = await api.summary()
    return {
        CONF_BASE_URL: api.base_url,
        CONF_API_KEY: data[CONF_API_KEY].strip(),
        CONF_ACCOUNT_ID: payload["user"]["id"],
    }


def _schema(data=None, *, name=False):
    data = data or {}
    fields = {
        vol.Required(CONF_BASE_URL, default=data.get(CONF_BASE_URL, "")): str,
        vol.Required(CONF_API_KEY): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
    if name:
        fields[vol.Optional("name", default=DEFAULT_NAME)] = str
    return vol.Schema(fields)


class ShelfShareConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _validate(self, user_input, errors):
        try:
            return await _validate_input(self.hass, user_input)
        except InvalidAuth:
            errors["base"] = "invalid_auth"
        except InvalidResponse:
            errors["base"] = "invalid_response"
        except CannotConnect:
            errors["base"] = "cannot_connect"
        except RateLimited:
            errors["base"] = "rate_limited"
        except ValueError:
            errors["base"] = "invalid_url"
        return None

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None and (
            info := await self._validate(user_input, errors)
        ):
            await self.async_set_unique_id(
                account_unique_id(info[CONF_BASE_URL], info[CONF_ACCOUNT_ID])
            )
            self._abort_if_unique_id_configured()
            for entry in self._async_current_entries():
                if entry.unique_id == info[CONF_BASE_URL]:
                    await self.hass.config_entries.async_reload(entry.entry_id)
                    self._abort_if_unique_id_configured()
                    if entry.unique_id == info[CONF_BASE_URL]:
                        return self.async_abort(reason="legacy_entry_reauth")
            return self.async_create_entry(
                title=user_input.get("name", "").strip() or DEFAULT_NAME,
                data=info,
                options={CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL},
            )
        return self.async_show_form(
            step_id="user", data_schema=_schema(user_input, name=True), errors=errors
        )

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        return await self._update_credentials("reauth_confirm", user_input)

    async def async_step_reconfigure(self, user_input=None):
        return await self._update_credentials("reconfigure", user_input)

    async def _update_credentials(self, step_id, user_input):
        entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        if entry is None:
            return self.async_abort(reason="unknown")
        errors = {}
        if user_input is not None and (
            info := await self._validate(user_input, errors)
        ):
            previous_account = entry.data.get(CONF_ACCOUNT_ID)
            if previous_account and previous_account != info[CONF_ACCOUNT_ID]:
                errors["base"] = "wrong_account"
            else:
                unique_id = account_unique_id(
                    info[CONF_BASE_URL], info[CONF_ACCOUNT_ID]
                )
                if any(
                    other.entry_id != entry.entry_id and other.unique_id == unique_id
                    for other in self._async_current_entries()
                ):
                    return self.async_abort(reason="already_configured")
                self.hass.config_entries.async_update_entry(
                    entry, data=info, unique_id=unique_id
                )
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(
                    reason="reauth_successful"
                    if step_id == "reauth_confirm"
                    else "reconfigure_successful"
                )
        return self.async_show_form(
            step_id=step_id,
            data_schema=_schema(user_input or dict(entry.data)),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(entry):
        return ShelfShareOptionsFlow(entry)


class ShelfShareOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, entry):
        self._entry = entry

    async def async_step_init(self, user_input=None):
        summary = self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id)
        steps = ["polling"]
        if summary is not None and summary.calendar_reminders is not None:
            steps.extend(("reminder_default", "event_reminder", "series_reminder"))
        if summary is not None and summary.lending_reminders is not None:
            steps.append("lending_reminders")
        if summary is not None and summary.event_alerts is not None:
            steps.append("event_alerts")
        if len(steps) == 1:
            return await self.async_step_polling(user_input)
        return self.async_show_menu(step_id="init", menu_options=steps)

    async def async_step_event_alerts(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data={**self._entry.options, **user_input})
        return self.async_show_form(step_id="event_alerts", data_schema=vol.Schema({
            vol.Required(CONF_EVENT_ALERTS, default=self._entry.options.get(CONF_EVENT_ALERTS, False)): bool,
        }))

    async def async_step_lending_reminders(self, user_input=None):
        if user_input is not None:
            options = {**self._entry.options, CONF_LENDING_REMINDERS: user_input}
            return self.async_create_entry(title="", data=options)
        current = self._entry.options.get(CONF_LENDING_REMINDERS, {})
        fields = {vol.Required(kind, default=current.get(kind, False)): bool for kind in LENDING_NOTICE_TYPES}
        for field, default, minimum in (
            ("pickup_hours", 0, 0), ("club_due_hours", 24, 1), ("personal_hours", 0, 0),
        ):
            fields[vol.Required(field, default=current.get(field, default))] = vol.All(
                vol.Coerce(int), vol.Range(min=minimum, max=365 * 24)
            )
        return self.async_show_form(step_id="lending_reminders", data_schema=vol.Schema(fields))

    async def async_step_polling(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data={**self._entry.options, **user_input})
        return self.async_show_form(
            step_id="polling",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=self._entry.options.get(
                            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                        ),
                    ): vol.All(vol.Coerce(int), vol.Range(min=30, max=3600)),
                }
            ),
        )

    async def async_step_reminder_default(self, user_input=None):
        current = self._entry.options.get(CONF_REMINDER_DEFAULT, REMINDER_OFF)
        if user_input is not None:
            minutes = user_input["lead_time"] if user_input["enabled"] else REMINDER_OFF
            return self.async_create_entry(title="", data={**self._entry.options, CONF_REMINDER_DEFAULT: minutes})
        return self.async_show_form(
            step_id="reminder_default",
            data_schema=vol.Schema({
                vol.Required("enabled", default=current != REMINDER_OFF): bool,
                vol.Required("lead_time", default=current if current >= 0 else DEFAULT_REMINDER_MINUTES):
                    vol.All(vol.Coerce(int), vol.Range(min=0, max=MAX_REMINDER_MINUTES)),
            }),
        )

    async def async_step_event_reminder(self, user_input=None):
        return await self._choose_reminder("event_reminder", user_input, series=False)

    async def async_step_series_reminder(self, user_input=None):
        return await self._choose_reminder("series_reminder", user_input, series=True)

    async def _choose_reminder(self, step, user_input, *, series):
        summary = self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id)
        calendar = summary.calendar_coordinator if summary else None
        if calendar is None or not calendar.last_update_success:
            return self.async_abort(reason="calendar_unavailable")
        options = {}
        now = dt_util.utcnow()
        for date in calendar.data or []:
            if date.event.start < now or (series and date.occurrence_id is None):
                continue
            key = f"event:{date.event_id}" if series else date.key
            start = dt_util.as_local(date.event.start).strftime("%Y-%m-%d %H:%M")
            options.setdefault(key, f"{date.event.summary} ({start})")
        if not options:
            return self.async_abort(reason="no_calendar_dates")
        if user_input is not None and user_input["calendar_date"] in options:
            self._reminder_key = user_input["calendar_date"]
            self._reminder_label = options[self._reminder_key]
            return await self.async_step_event_timing()
        return self.async_show_form(
            step_id=step,
            data_schema=vol.Schema({
                vol.Required("calendar_date"): SelectSelector(SelectSelectorConfig(options=[
                    {"value": key, "label": label} for key, label in options.items()
                ])),
            }),
        )

    async def async_step_event_timing(self, user_input=None):
        options = dict(self._entry.options)
        overrides = dict(options.get(CONF_REMINDER_OVERRIDES, {}))
        if user_input is not None:
            mode = user_input["mode"]
            if mode == "inherit":
                overrides.pop(self._reminder_key, None)
            else:
                overrides[self._reminder_key] = REMINDER_OFF if mode == "skip" else user_input["lead_time"]
            options[CONF_REMINDER_OVERRIDES] = overrides
            return self.async_create_entry(title="", data=options)
        current = overrides.get(self._reminder_key)
        mode = "inherit" if current is None else "skip" if current == REMINDER_OFF else "custom"
        return self.async_show_form(
            step_id="event_timing",
            description_placeholders={"event": self._reminder_label},
            data_schema=vol.Schema({
                vol.Required("mode", default=mode): SelectSelector(SelectSelectorConfig(
                    options=["inherit", "custom", "skip"], translation_key="reminder_mode"
                )),
                vol.Required("lead_time", default=current if current is not None and current >= 0 else DEFAULT_REMINDER_MINUTES):
                    vol.All(vol.Coerce(int), vol.Range(min=0, max=MAX_REMINDER_MINUTES)),
            }),
        )
