from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component

from custom_components.shelfshare.const import CONF_LENDING_REMINDERS, EVENT_LENDING_REMINDER_DUE
from custom_components.shelfshare.lending_reminders import LendingReminders, Loan

NOW = datetime(2026, 12, 5, 16, tzinfo=UTC)


def loan(loan_id, status, deadline, direction=None):
    return Loan(loan_id, status, "Catan", "Board Club" if status != "personal" else None,
                direction, deadline, "https://app.example.test/lend-games")


@pytest.fixture
def lending(hass, entry, freezer, monkeypatch):
    freezer.move_to(NOW)
    monkeypatch.setattr("custom_components.shelfshare.reminders.async_track_point_in_utc_time", Mock(return_value=Mock()))
    api = SimpleNamespace(lending_reminders=AsyncMock(return_value=[]))
    summary = SimpleNamespace(entry=entry, api=api, update_interval=timedelta(minutes=5))
    reminders = LendingReminders(hass, summary)
    monkeypatch.setattr(reminders.lending, "async_refresh", AsyncMock())
    monkeypatch.setattr(reminders.lending, "async_add_listener", Mock(return_value=Mock()))
    events = []
    unsubscribe = hass.bus.async_listen(EVENT_LENDING_REMINDER_DUE, lambda event: events.append(event.data))
    try:
        yield reminders, events, api
    finally:
        reminders._async_close()
        unsubscribe()


async def test_ready_hold_and_personal_reminder_are_distinct(hass, entry, lending):
    reminders, events, api = lending
    assert await reminders.lending._async_update_data() == []
    api.lending_reminders.assert_not_awaited()
    hass.config_entries.async_update_entry(entry, options={CONF_LENDING_REMINDERS: {
        "pickup": True, "personal": True, "pickup_hours": 0, "personal_hours": 0,
    }})
    reminders.lending.data = [
        loan("ready", "ready", NOW + timedelta(hours=5)),
        loan("expired", "ready", NOW - timedelta(seconds=1)),
        loan("personal", "personal", NOW, "lent"),
    ]
    await reminders.async_setup()
    await reminders._async_deliver(NOW)
    await hass.async_block_till_done()
    assert len(events) == 2
    pickup, personal = [event["reminder_id"] for event in events]
    assert set(events[0]) == {"entry_id", "reminder_id"}
    details = await reminders.async_details(pickup)
    assert details["kind"] == "pickup"
    assert details["deadline"] == (NOW + timedelta(hours=5)).isoformat()
    personal_details = await reminders.async_details(personal)
    assert personal_details["kind"] == "personal"
    assert personal_details["direction"] == "lent"
    await reminders.async_acknowledge(pickup)
    await reminders._async_deliver(NOW)
    assert len(events) == 2


async def test_renewal_and_return_suppress_stale_deadlines(hass, entry, freezer, lending):
    reminders, events, _ = lending
    hass.config_entries.async_update_entry(entry, options={CONF_LENDING_REMINDERS: {
        "club_due": True, "club_due_hours": 24, "club_overdue": True,
    }})
    first = loan("club", "loan", NOW + timedelta(hours=12))
    renewed = loan("club", "loan", NOW + timedelta(days=4))
    reminders.lending.data = [first]
    await reminders.async_setup()
    await reminders._async_deliver(NOW)
    await hass.async_block_till_done()
    original_id = events[0]["reminder_id"]

    async def renew():
        reminders.lending.data = [renewed]

    reminders.lending.async_refresh.side_effect = renew
    with pytest.raises(ServiceValidationError):
        await reminders.async_details(original_id)
    freezer.move_to(renewed.deadline - timedelta(hours=23))
    await reminders._async_deliver(NOW)
    await hass.async_block_till_done()
    due = (await reminders.async_details(events[-1]["reminder_id"]))
    assert due["kind"] == "club_due"
    assert due["deadline"] == renewed.deadline.isoformat()
    freezer.move_to(renewed.deadline)
    await reminders._async_deliver(NOW)
    await hass.async_block_till_done()
    overdue_id = events[-1]["reminder_id"]
    assert (await reminders.async_details(overdue_id))["kind"] == "club_overdue"

    async def returned():
        reminders.lending.data = []

    reminders.lending.async_refresh.side_effect = returned
    with pytest.raises(ServiceValidationError):
        await reminders.async_details(overdue_id)


@pytest.fixture
def lending_blueprint(tmp_path):
    source = Path(__file__).resolve().parents[1] / "examples" / "loan-reminder.yaml"
    destination = tmp_path / "blueprints" / "automation" / "shelfshare" / source.name
    destination.parent.mkdir(parents=True)
    destination.write_bytes(source.read_bytes())
    return tmp_path


async def test_lending_blueprint_sends_private_personal_reminder(hass, lending_blueprint):
    hass.config.config_dir = str(lending_blueprint)
    calls = []

    async def details(call):
        assert call.data == {"entry_id": "account", "reminder_id": "personal:next"}
        return {
            "kind": "personal", "game_name": "Catan", "library_name": None,
            "direction": "borrowed", "deadline": NOW.isoformat(),
            "notification_id": "stable-tag", "url": "https://app.example.test/lend-games?lendId=1",
        }

    async def record(call):
        calls.append(call)

    hass.services.async_register("shelfshare", "lending_reminder_details", details, supports_response=SupportsResponse.ONLY)
    hass.services.async_register("shelfshare", "acknowledge_lending_reminder", record)
    hass.services.async_register("notify", "mobile_app_test", record)
    assert await async_setup_component(hass, "automation", {"automation": [{
        "id": "loan_reminder", "alias": "Loan reminder",
        "use_blueprint": {
            "path": "shelfshare/loan-reminder.yaml",
            "input": {"shelfshare_account": "account", "phone_notification": "notify.mobile_app_test"},
        },
    }]})
    await hass.async_block_till_done()
    hass.bus.async_fire(EVENT_LENDING_REMINDER_DUE, {"entry_id": "other", "reminder_id": "personal:next"})
    await hass.async_block_till_done()
    assert calls == []
    hass.bus.async_fire(EVENT_LENDING_REMINDER_DUE, {"entry_id": "account", "reminder_id": "personal:next"})
    await hass.async_block_till_done()
    assert [call.service for call in calls] == ["mobile_app_test", "acknowledge_lending_reminder"]
    assert "Reminder for a game you borrowed" in calls[0].data["message"]
    assert calls[0].data["data"]["tag"] == "stable-tag"
    assert calls[0].data["data"]["url"].endswith("lendId=1")
