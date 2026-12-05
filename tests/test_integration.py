from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryAuthFailed, ServiceValidationError
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.shelfshare import _register_services, _resolve_coordinator
from custom_components.shelfshare.api import (
    CannotConnect,
    InvalidAuth,
    RateLimited,
    normalize_base_url,
)
from custom_components.shelfshare.coordinator import ShelfShareCoordinator
from custom_components.shelfshare.const import CONF_LENDING_REMINDERS, CONF_REMINDER_OVERRIDES
from custom_components.shelfshare.diagnostics import async_get_config_entry_diagnostics
from custom_components.shelfshare.sensor import SENSOR_DESCRIPTIONS, ShelfShareSensor


async def test_calendar_setup_preserves_sensors_and_returns_active_event(hass, entry, summary):
    from homeassistant.helpers import entity_registry as er

    now = dt_util.utcnow()
    calendar_row = {
        "event_id": "game-night",
        "occurrence_id": "game-night-date",
        "name": "Board game night",
        "starts_at": (now - timedelta(hours=1)).isoformat(),
        "ends_at": (now + timedelta(hours=1)).isoformat(),
        "url": "https://example.com/event/game-night?occurrenceId=game-night-date",
    }
    with (
        patch(
            "custom_components.shelfshare.coordinator.ShelfShareApi.summary",
            return_value={**summary, "calendar_version": 1},
        ),
        patch(
            "custom_components.shelfshare.coordinator.ShelfShareApi.calendar",
            return_value=[calendar_row],
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    registry = er.async_get(hass)
    calendar_id = registry.async_get_entity_id(
        "calendar", "shelfshare", f"{entry.entry_id}_game_night_calendar"
    )
    assert hass.states.get(calendar_id).state == "on"
    assert hass.states.get(calendar_id).attributes["description"] == calendar_row["url"]
    assert registry.async_get_entity_id(
        "sensor", "shelfshare", f"{entry.entry_id}_upcoming_events_count"
    )


async def test_reminder_options_set_and_remove_an_occurrence_override(hass, entry, summary):
    start = dt_util.utcnow() + timedelta(days=1)
    with (
        patch(
            "custom_components.shelfshare.coordinator.ShelfShareApi.summary",
            return_value={**summary, "calendar_version": 1, "calendar_packing_version": 1},
        ),
        patch(
            "custom_components.shelfshare.coordinator.ShelfShareApi.calendar",
            return_value=[{
                "event_id": "game-night", "occurrence_id": "first-date", "name": "Board game night",
                "starts_at": start.isoformat(), "ends_at": (start + timedelta(hours=2)).isoformat(),
                "url": "https://example.com/event/game-night?occurrenceId=first-date",
            }],
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        async def change(mode):
            options = hass.config_entries.options
            menu = await options.async_init(entry.entry_id)
            assert menu["type"] is FlowResultType.MENU
            flow_id = menu["flow_id"]
            selected = await options.async_configure(flow_id, {"next_step_id": "event_reminder"})
            assert selected["step_id"] == "event_reminder"
            timing = await options.async_configure(flow_id, {"calendar_date": "date:first-date"})
            assert timing["step_id"] == "event_timing"
            result = await options.async_configure(flow_id, {"mode": mode, "lead_time": 20})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            await hass.async_block_till_done()

        await change("custom")
        assert entry.options[CONF_REMINDER_OVERRIDES] == {"date:first-date": 20}
        await change("inherit")
        assert entry.options[CONF_REMINDER_OVERRIDES] == {}


async def test_lending_options_are_opt_in_and_enable_polling(hass, entry, summary):
    with (
        patch(
            "custom_components.shelfshare.coordinator.ShelfShareApi.summary",
            return_value={**summary, "lending_reminders_version": 1},
        ),
        patch("custom_components.shelfshare.coordinator.ShelfShareApi.lending_reminders", return_value=[]) as fetch,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        fetch.assert_not_awaited()
        options = hass.config_entries.options
        menu = await options.async_init(entry.entry_id)
        assert "lending_reminders" in menu["menu_options"]
        flow_id = menu["flow_id"]
        await options.async_configure(flow_id, {"next_step_id": "lending_reminders"})
        result = await options.async_configure(flow_id, {
            "pickup": True, "pickup_hours": 0, "club_due": True, "club_due_hours": 12,
            "club_overdue": False, "personal": False, "personal_hours": 0,
        })
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert entry.options[CONF_LENDING_REMINDERS]["club_due_hours"] == 12
        fetch.assert_awaited()


async def test_different_accounts_share_backend(hass):
    first = MockConfigEntry(
        domain="shelfshare", unique_id="https://example.com|account-one", data={}
    )
    first.add_to_hass(hass)
    with (
        patch(
            "custom_components.shelfshare.config_flow._validate_input",
            return_value={
                "base_url": "https://example.com",
                "api_key": "key-two",
                "account_id": "account-two",
            },
        ),
        patch("custom_components.shelfshare.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            "shelfshare",
            context={"source": config_entries.SOURCE_USER},
            data={"base_url": "https://example.com", "api_key": "key-two"},
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["result"].unique_id == "https://example.com|account-two"
        await hass.async_block_till_done()


async def test_duplicate_account_is_rejected(hass, entry):
    with patch(
        "custom_components.shelfshare.config_flow._validate_input",
        return_value=dict(entry.data),
    ):
        result = await hass.config_entries.flow.async_init(
            "shelfshare",
            context={"source": config_entries.SOURCE_USER},
            data={"base_url": "https://example.com/", "api_key": "rotated"},
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    "source,step",
    [
        (config_entries.SOURCE_REAUTH, "reauth_confirm"),
        (config_entries.SOURCE_RECONFIGURE, "reconfigure"),
    ],
)
async def test_recovery_preserves_entry_and_rejects_wrong_account(
    hass, entry, source, step
):
    result = await hass.config_entries.flow.async_init(
        "shelfshare",
        context={"source": source, "entry_id": entry.entry_id},
        data=dict(entry.data) if source == config_entries.SOURCE_REAUTH else None,
    )
    assert result["step_id"] == step
    wrong = {**entry.data, "account_id": "account-two"}
    with patch(
        "custom_components.shelfshare.config_flow._validate_input", return_value=wrong
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"base_url": "https://example.com", "api_key": "wrong"}
        )
    assert result["errors"] == {"base": "wrong_account"}
    replacement = {**entry.data, "api_key": "rotated"}
    original_id, original_unique = entry.entry_id, entry.unique_id
    with (
        patch(
            "custom_components.shelfshare.config_flow._validate_input",
            return_value=replacement,
        ),
        patch.object(hass.config_entries, "async_reload", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"base_url": "https://example.com", "api_key": "rotated"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert entry.entry_id == original_id and entry.unique_id == original_unique
    assert entry.data["api_key"] == "rotated"


async def test_legacy_setup_preserves_entity_unique_id(hass, summary):
    legacy = MockConfigEntry(
        domain="shelfshare",
        unique_id="https://example.com",
        data={"base_url": "https://example.com", "api_key": "old-key"},
    )
    legacy.add_to_hass(hass)
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    existing = registry.async_get_or_create(
        "sensor",
        "shelfshare",
        f"{legacy.entry_id}_upcoming_events_count",
        config_entry=legacy,
        suggested_object_id="shelfshare_upcoming_events",
    )
    registry.async_update_entity(
        existing.entity_id,
        new_entity_id="sensor.my_game_nights",
        name="Game night count",
    )
    with patch(
        "custom_components.shelfshare.coordinator.ShelfShareApi.summary",
        return_value=summary,
    ):
        assert await hass.config_entries.async_setup(legacy.entry_id)
        await hass.async_block_till_done()
    assert legacy.unique_id == "https://example.com|account-one"
    assert legacy.data["account_id"] == "account-one"
    assert (
        er.async_get(hass).async_get_entity_id(
            "sensor", "shelfshare", f"{legacy.entry_id}_upcoming_events_count"
        )
        == "sensor.my_game_nights"
    )
    assert registry.async_get("sensor.my_game_nights").name == "Game night count"


async def test_poll_errors_preserve_snapshot_and_health(hass, entry, summary):
    coordinator = ShelfShareCoordinator(hass, entry)
    with patch.object(coordinator.api, "summary", return_value=summary):
        await coordinator.async_refresh()
    assert coordinator.last_update_success
    with patch.object(coordinator.api, "summary", side_effect=CannotConnect):
        await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator.data == summary
    assert coordinator.api_health_status == "degraded"
    with patch.object(coordinator.api, "summary", return_value=summary):
        await coordinator.async_refresh()
    assert coordinator.last_update_success and coordinator.api_health_status == "ok"


async def test_rate_limit_backoff(hass, entry):
    coordinator = ShelfShareCoordinator(hass, entry)
    with patch.object(
        coordinator.api, "summary", side_effect=RateLimited(120)
    ) as request:
        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()
        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()
        assert request.call_count == 1
    assert coordinator.api_health_status == "rate_limited"


async def test_auth_health_is_specific(hass, entry):
    coordinator = ShelfShareCoordinator(hass, entry)
    with (
        patch.object(coordinator.api, "summary", side_effect=InvalidAuth),
        pytest.raises(ConfigEntryAuthFailed),
    ):
        await coordinator._async_update_data()
    assert coordinator.api_health_status == "auth_error"


async def test_ambiguous_actions_never_choose_first_account(hass, entry):
    hass.data["shelfshare"] = {"one": object(), "two": object()}
    with pytest.raises(ServiceValidationError):
        _resolve_coordinator(hass, None)
    assert _resolve_coordinator(hass, "two") is hass.data["shelfshare"]["two"]


async def test_accept_and_decline_cannot_reach_backend(hass, entry):
    coordinator = ShelfShareCoordinator(hass, entry)
    with patch.object(coordinator.api, "action") as action:
        for decision in ("accept", "decline"):
            with pytest.raises(ServiceValidationError):
                await coordinator.async_run_action(
                    {"action": "notification_action", "decision": decision}
                )
    action.assert_not_called()


async def test_action_returns_open_url(hass, entry):
    coordinator = ShelfShareCoordinator(hass, entry)
    hass.data["shelfshare"] = {entry.entry_id: coordinator}
    _register_services(hass)
    with (
        patch.object(
            coordinator.api,
            "action",
            return_value={
                "success": True,
                "url": "https://app.belovezem.com/notifications?focus=123",
            },
        ),
        patch.object(coordinator, "async_request_refresh"),
    ):
        result = await hass.services.async_call(
            "shelfshare",
            "run_notification_action",
            {
                "notification_id": 123,
                "notification_type": "lend_request",
                "related_id": "456",
                "decision": "view",
            },
            blocking=True,
            return_response=True,
        )
    assert result["url"].endswith("focus=123")


async def test_native_diagnostics_redact_accounts_and_content(hass, entry):
    coordinator = ShelfShareCoordinator(hass, entry)
    hass.data["shelfshare"] = {entry.entry_id: coordinator}
    with patch.object(
        coordinator.api,
        "diagnostics",
        return_value={
            "auth": {"key_prefix": "private-key", "key_id": "private-id"},
            "rate_limits": {"summary": {"max_requests": 120, "user_id": "private-id"}},
            "health": {"recent_failures_last_hour": 2},
        },
    ):
        result = await async_get_config_entry_diagnostics(hass, entry)
    assert "private" not in str(result) and "account-one" not in str(result)
    assert result["server"]["rate_limits"]["summary"] == {"max_requests": 120}


async def test_sensor_attributes_filter_legacy_identity_fields(hass, entry, summary):
    coordinator = ShelfShareCoordinator(hass, entry)
    coordinator.async_set_updated_data(
        {
            **summary,
            "libraries": [
                {
                    "id": "library",
                    "name": "Our games",
                    "owner_id": "private-id",
                    "members": ["private-id"],
                    "is_owned": True,
                }
            ],
            "notifications": [
                {
                    "id": 1,
                    "message": "private-id invited you",
                    "user_id": "private-id",
                    "type": "library_invite",
                }
            ],
            "lent_out_active": [{"id": 2, "lender_id": "private-id", "status": "lend"}],
        }
    )
    for key in (
        "libraries_count",
        "unread_notifications_count",
        "lent_out_active_count",
    ):
        sensor = ShelfShareSensor(
            coordinator,
            entry,
            next(item for item in SENSOR_DESCRIPTIONS if item.key == key),
        )
        assert "private-id" not in str(sensor.extra_state_attributes)


@pytest.mark.parametrize(
    "url",
    [
        "https://user:password@example.com",
        "https://example.com?key=secret",
        "http://example.com",
        "file:///tmp/key",
    ],
)
def test_unsafe_backend_urls_rejected(url):
    with pytest.raises(ValueError):
        normalize_base_url(url)


async def test_setup_cannot_silently_switch_known_account(hass, entry, summary):
    summary["user"]["id"] = "account-two"
    with (
        patch(
            "custom_components.shelfshare.coordinator.ShelfShareApi.summary",
            return_value=summary,
        ),
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.data["account_id"] == "account-one"
    assert "shelfshare" not in hass.data


async def test_health_explains_stale_business_data(hass, entry, summary):
    coordinator = ShelfShareCoordinator(hass, entry)
    coordinator.async_set_updated_data(summary)
    business = ShelfShareSensor(coordinator, entry, SENSOR_DESCRIPTIONS[0])
    health = ShelfShareSensor(
        coordinator,
        entry,
        next(item for item in SENSOR_DESCRIPTIONS if item.key == "api_health"),
    )
    with patch.object(coordinator.api, "summary", side_effect=CannotConnect):
        await coordinator.async_refresh()
    assert business.available is False
    assert health.available is True and health.native_value == "degraded"


async def test_revoked_action_key_requests_reauthentication(hass, entry):
    from homeassistant.exceptions import HomeAssistantError

    coordinator = ShelfShareCoordinator(hass, entry)
    with (
        patch.object(coordinator.api, "action", side_effect=InvalidAuth),
        patch.object(entry, "async_start_reauth") as reauth,
    ):
        with pytest.raises(HomeAssistantError):
            await coordinator.async_run_action(
                {"action": "mark_notification_read", "notificationId": 123}
            )
        reauth.assert_called_once_with(hass)


async def test_read_only_action_error_does_not_start_reauthentication(hass, entry):
    from custom_components.shelfshare.api import ActionForbidden

    coordinator = ShelfShareCoordinator(hass, entry)
    with (
        patch.object(coordinator.api, "action", side_effect=ActionForbidden),
        patch.object(entry, "async_start_reauth") as reauth,
    ):
        with pytest.raises(ServiceValidationError):
            await coordinator.async_run_action(
                {"action": "mark_notification_read", "notificationId": 123}
            )
        reauth.assert_not_called()
