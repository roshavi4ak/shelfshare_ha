from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest
from homeassistant.components.calendar import CalendarEvent
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component

from custom_components.shelfshare.calendar import CalendarDate
from custom_components.shelfshare.const import (
    CONF_REMINDER_DEFAULT,
    CONF_REMINDER_OVERRIDES,
    EVENT_REMINDER_DUE,
    REMINDER_OFF,
)
from custom_components.shelfshare.reminders import CalendarReminders

NOW = datetime(2026, 12, 5, 16, tzinfo=UTC)
PACKING = {
    "title": "Game night",
    "venue": "Table room",
    "event_games": ["Azul"],
    "table_games": ["Catan"],
    "event_games_scope": "series",
}


def date(event, occurrence, start):
    return CalendarDate(event, occurrence, CalendarEvent(
        start=start, end=start + timedelta(hours=1), summary=PACKING["title"],
        description="https://app.example.test/event/game",
    ))


@pytest.fixture
def scheduler(hass, entry, freezer, monkeypatch):
    freezer.move_to(NOW)
    alarm = Mock(side_effect=lambda *_: Mock())
    monkeypatch.setattr("custom_components.shelfshare.reminders.async_track_point_in_utc_time", alarm)
    calendar = SimpleNamespace(
        last_update_success=True, data=[], async_refresh=AsyncMock(),
        async_add_listener=Mock(return_value=Mock()), packing=AsyncMock(return_value=PACKING),
    )
    reminders = CalendarReminders(hass, entry, calendar)
    events = []
    unsubscribe = hass.bus.async_listen(EVENT_REMINDER_DUE, lambda event: events.append(event.data))
    try:
        yield reminders, calendar, alarm, events
    finally:
        unsubscribe()
        reminders._async_close()


async def test_occurrence_override_series_default_inheritance_and_skip(hass, entry, scheduler):
    reminders, calendar, alarm, _ = scheduler
    hass.config_entries.async_update_entry(entry, options={
        CONF_REMINDER_DEFAULT: 45,
        CONF_REMINDER_OVERRIDES: {"event:series": 60, "date:late": 20, "date:skip": REMINDER_OFF},
    })
    start = NOW + timedelta(hours=2)
    calendar.data = [date("series", "late", start), date("series", "regular", start),
                     date("series", "skip", start), date("one-off", None, start)]
    assert [reminders._due(item) for item in calendar.data] == [
        start - timedelta(minutes=20), start - timedelta(minutes=60), None,
        start - timedelta(minutes=45),
    ]
    await reminders.async_setup()
    assert alarm.call_args.args[-1] == start - timedelta(minutes=60)


async def test_cancellation_and_reschedule_revalidate_before_delivery(hass, entry, freezer, scheduler):
    reminders, calendar, alarm, events = scheduler
    hass.config_entries.async_update_entry(entry, options={CONF_REMINDER_DEFAULT: 45})
    start = NOW + timedelta(minutes=45)
    calendar.data = [date("series", "moved", start), date("series", "cancelled", start)]
    moved = date("series", "moved", start + timedelta(hours=2))

    async def refresh():
        calendar.data = [moved]

    calendar.async_refresh.side_effect = refresh
    await reminders._async_deliver(NOW)
    await hass.async_block_till_done()
    assert events == []
    assert alarm.call_args.args[-1] == NOW + timedelta(hours=2)
    freezer.move_to(NOW + timedelta(hours=2, minutes=1))
    await reminders._async_deliver(NOW)
    await hass.async_block_till_done()
    assert [event["reminder_id"] for event in events] == ["date:moved"]
    assert set(events[0]) == {"entry_id", "reminder_id"}
    calendar.packing.return_value = None
    with pytest.raises(ServiceValidationError):
        await reminders.async_details("date:moved")


async def test_simultaneous_reminders_retry_and_ack_survives_restart(hass, entry, freezer, scheduler):
    reminders, calendar, _, events = scheduler
    hass.config_entries.async_update_entry(entry, options={CONF_REMINDER_DEFAULT: 45})
    start = NOW + timedelta(minutes=30)
    calendar.data = [date("series", "first", start), date("series", "second", start)]
    await reminders.async_setup()
    await reminders._async_deliver(NOW)
    await hass.async_block_till_done()
    assert [event["reminder_id"] for event in events] == ["date:first", "date:second"]
    assert (await reminders.async_details("date:first"))["event_games"] == ["Azul"]
    initial = await reminders.async_details("date:second")
    await reminders.async_acknowledge("date:first")
    await reminders._async_deliver(NOW)
    assert len(events) == 2
    freezer.move_to(NOW + timedelta(minutes=6))
    reminders._async_close()
    restarted = CalendarReminders(hass, entry, calendar)
    await restarted.async_setup()
    await restarted._async_deliver(NOW)
    await hass.async_block_till_done()
    assert [event["reminder_id"] for event in events[2:]] == ["date:second"]
    assert (await restarted.async_details("date:second"))["notification_id"] == initial["notification_id"]
    restarted._async_close()


def test_due_time_uses_real_elapsed_minutes_through_dst(hass, entry, scheduler):
    reminders, _, _, _ = scheduler
    hass.config_entries.async_update_entry(entry, options={CONF_REMINDER_DEFAULT: 60})
    local = datetime(2026, 3, 29, 4, 30, tzinfo=ZoneInfo("Europe/Kyiv"))
    start = local.astimezone(UTC)
    due = reminders._due(date("one", None, start))
    assert due.astimezone(local.tzinfo).hour == 2


@pytest.fixture
def blueprint_dir(tmp_path):
    source = Path(__file__).resolve().parents[1] / "examples" / "game-night-reminder.yaml"
    destination = tmp_path / "blueprints" / "automation" / "shelfshare" / source.name
    destination.parent.mkdir(parents=True)
    destination.write_bytes(source.read_bytes())
    return tmp_path


async def test_reminder_blueprint_delivers_and_acknowledges_in_home_assistant(hass, blueprint_dir):
    hass.config.config_dir = str(blueprint_dir)
    sent = []

    async def details(call):
        assert call.data == {"entry_id": "account", "reminder_id": "date:next"}
        return {**PACKING, "starts_at": NOW.isoformat(), "notification_id": "stable-tag",
                "url": "https://app.example.test/event/night?occurrenceId=next"}

    async def notify(call):
        sent.append(("notification", call.data))

    async def acknowledge(call):
        sent.append(("acknowledged", call.data))

    hass.services.async_register("shelfshare", "calendar_reminder_details", details, supports_response=SupportsResponse.ONLY)
    hass.services.async_register("shelfshare", "acknowledge_calendar_reminder", acknowledge)
    hass.services.async_register("notify", "mobile_app_test", notify)
    assert await async_setup_component(hass, "automation", {"automation": [{
        "id": "packing_reminder", "alias": "Packing reminder",
        "use_blueprint": {
            "path": "shelfshare/game-night-reminder.yaml",
            "input": {"shelfshare_account": "account", "phone_notification": "notify.mobile_app_test"},
        },
    }]})
    await hass.async_block_till_done()
    hass.bus.async_fire(EVENT_REMINDER_DUE, {"entry_id": "other", "reminder_id": "date:next"})
    await hass.async_block_till_done()
    assert sent == []
    hass.bus.async_fire(EVENT_REMINDER_DUE, {"entry_id": "account", "reminder_id": "date:next"})
    await hass.async_block_till_done()
    assert [action for action, _ in sent] == ["notification", "acknowledged"]
    message = sent[0][1]
    assert "Series packing list: Azul" in message["message"]
    assert "Games to bring to this date's tables: Catan" in message["message"]
    assert message["data"]["tag"] == "stable-tag"
    assert message["data"]["url"].endswith("occurrenceId=next")
