import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.calendar import CalendarEvent
from homeassistant.core import SupportsResponse
from homeassistant.helpers import intent
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import load_yaml

from custom_components.shelfshare.api import InvalidResponse
from custom_components.shelfshare.calendar import CalendarDate
from custom_components.shelfshare.const import CONF_EVENT_ALERTS
from custom_components.shelfshare.event_alerts import EventObservations
from custom_components.shelfshare.game_table import GameTables


async def test_event_observations_require_explicit_cancellation(hass, entry, freezer):
    now = datetime(2026, 12, 6, 15, tzinfo=UTC)
    freezer.move_to(now)
    date = CalendarDate("series", "occurrence", CalendarEvent(now + timedelta(hours=2), now + timedelta(hours=4), "Game night"))
    row = {
        "event_id": date.event_id, "occurrence_id": date.occurrence_id,
        "name": "Game night", "starts_at": date.event.start.isoformat(),
        "ends_at": date.event.end.isoformat(), "location_name": "Club",
        "cancelled": False, "url": "https://example.test/event/series?occurrenceId=occurrence",
    }
    observations = AsyncMock(return_value=[row])
    summary = SimpleNamespace(entry=entry, api=SimpleNamespace(event_observations=observations), update_interval=timedelta(minutes=5))
    calendar = SimpleNamespace(data=[date], last_update_success=True, async_refresh=AsyncMock())
    hass.config_entries.async_update_entry(entry, options={CONF_EVENT_ALERTS: True})
    source = EventObservations(hass, summary, calendar)
    assert await source._fetch() == {}
    changed = {**row, "starts_at": (date.event.start + timedelta(minutes=10)).isoformat()}
    observations.return_value = [changed]
    moved = (await source._fetch())[date.key]
    assert moved["kind"] == "moved"
    observations.return_value = [{**changed, "cancelled": True}]
    calendar.data = []
    cancelled = (await source._fetch())[date.key]
    assert cancelled["kind"] == "cancelled"
    reopened = EventObservations(hass, summary, calendar)
    await reopened.async_load()
    assert (await reopened._fetch())[date.key]["id"] == cancelled["id"]
    observations.return_value = [changed]
    assert (await reopened._fetch())[date.key]["kind"] == "restored"
    observations.side_effect = InvalidResponse()
    with pytest.raises(InvalidResponse):
        await reopened._fetch()
    observations.side_effect = None
    observations.return_value = []
    assert await reopened._fetch() == {}


async def test_table_sessions_are_local_independent_and_reopen_for_review(hass, entry, freezer):
    now = datetime(2026, 12, 6, 15, tzinfo=UTC)
    freezer.move_to(now)
    backend = AsyncMock(return_value={"url": "https://example.test/personal/plays/ha-review?token=verified"})
    summary = SimpleNamespace(entry=entry, api=SimpleNamespace(game_table=backend))
    tables = GameTables(hass, summary)
    await tables.async_setup()
    await tables.async_command("select", {"table": "one", "game_id": "13", "game_name": "Catan"})
    await tables.async_command("select", {"table": "two", "game_id": "822", "game_name": "Carcassonne"})
    await tables.async_command("start", {"table": "one"})
    freezer.move_to(now + timedelta(minutes=40))
    await tables.async_command("start", {"table": "one"})
    result = await tables.async_command("end", {"table": "one"})
    assert result["review"]["duration_minutes"] == 40
    assert await tables.async_command("end", {"table": "one"}) == result
    assert (await tables.async_command("show", {"table": "two"}))["game_id"] == "822"
    backend.assert_not_awaited()
    reopened = GameTables(hass, summary)
    await reopened.async_setup()
    review = (await reopened.async_command("review", {"table": "one"}))["review"]
    assert review["session_id"] == result["review"]["session_id"]
    assert review["url"].endswith("token=verified")
    assert (await reopened.async_command("show", {"table": "one"})).get("review") is None


async def test_rules_requests_keep_the_original_game_and_notify_once(hass, entry, monkeypatch):
    ready = asyncio.Event()
    events = []
    hass.bus.async_listen("shelfshare_table_rules_ready", events.append)

    async def rule_answer(view, data):
        assert view == "table_rules"
        await ready.wait()
        return {"answer": "Trade on your turn.", "status": "ready", "citations": [{"from_page": 6, "to_page": 6}]}

    async def defer(task, timeout):
        assert timeout == 2
        if not task.done():
            raise TimeoutError
        return task.result()

    backend = AsyncMock(side_effect=rule_answer)
    tables = GameTables(hass, SimpleNamespace(entry=entry, api=SimpleNamespace(game_table=backend)))
    await tables.async_setup()
    await tables.async_command("select", {"table": "one", "game_id": "13", "game_name": "Catan"})
    question = {"table": "one", "question": "When can I trade?"}
    with monkeypatch.context() as patch:
        patch.setattr("custom_components.shelfshare.game_table.asyncio.wait_for", defer)
        pending = await tables.async_command("ask_rules", question)
        assert pending["status"] == "pending"
        assert await tables.async_command("ask_rules", question) == pending
    await tables.async_command("select", {"table": "one", "game_id": "822", "game_name": "Carcassonne"})
    ready.set()
    await tables._rule_tasks[pending["request_id"]]
    await hass.async_block_till_done()
    result = await tables.async_command("rules_result", {"request_id": pending["request_id"]})
    assert result["game_id"] == "13"
    assert result["citations"] == [{"from_page": 6, "to_page": 6}]
    backend.assert_awaited_once()
    assert [event.data["request_id"] for event in events] == [pending["request_id"]]


async def test_assist_package_reads_the_configured_account(hass):
    examples = Path(__file__).resolve().parents[1] / "examples"
    config = load_yaml(examples / "assist-package.yaml")
    hass.states.async_set("input_text.shelfshare_entry", "host-entry")

    async def game_table(call):
        assert call.data["entry_id"] == "host-entry"
        if call.data["command"] == "agenda":
            return {"event": {
                "title": "Game night at the club",
                "starts_at": "2026-12-10T18:00:00+00:00",
                "packing": {"event_games": ["Catan"], "table_games": ["Azul"]},
            }}
        if call.data["command"] == "pick":
            assert call.data["players"] == 5
            assert call.data["max_minutes"] == 60
            return {"items": [{"name": "7 Wonders"}], "attribution": "Data from BoardGameGeek"}
        return {"status": "needs_game"}

    hass.services.async_register("shelfshare", "game_table", game_table, supports_response=SupportsResponse.OPTIONAL)
    assert await async_setup_component(hass, "intent_script", config)
    examples = (
        ("ShelfShareNextGameNight", {}, "Game night at the club"),
        ("ShelfSharePacking", {}, "Catan, Azul"),
        ("ShelfSharePick", {"shelfshare_players": {"value": 5}, "shelfshare_minutes": {"value": 60}}, "7 Wonders"),
        ("ShelfShareRule", {"shelfshare_rule": {"value": "When may I trade?"}}, "Select the game and edition"),
    )
    for name, slots, expected in examples:
        result = await intent.async_handle(hass, "conversation", name, slots, language="en")
        assert expected in result.speech["plain"]["speech"]
