"""Local table selection and session state with a read-only ShelfShare lookup."""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api import CannotConnect, InvalidAuth, InvalidResponse, RateLimited, RulesForbidden
from .const import DOMAIN
from .coordinator import ShelfShareCoordinator

TABLE_EVENT = "shelfshare_table_changed"


class GameTables:
    def __init__(self, hass: HomeAssistant, summary: ShelfShareCoordinator) -> None:
        self.hass = hass
        self.summary = summary
        self.entry = summary.entry
        self._store = Store[dict[str, dict]](hass, 1, f"{DOMAIN}.game_tables.{self.entry.entry_id}")
        self._tables: dict[str, dict] = {}
        self._lock = asyncio.Lock()
        self._retry_at: datetime | None = None
        self._rule_tasks: dict[str, asyncio.Task] = {}

    async def async_setup(self) -> None:
        self._tables = await self._store.async_load() or {}
        self.entry.async_on_unload(self._async_close)

    @callback
    def _async_close(self) -> None:
        for task in self._rule_tasks.values():
            if not task.done():
                task.cancel()
        self._rule_tasks.clear()

    async def _read(self, view: str, payload: dict) -> dict:
        now = dt_util.utcnow()
        if self._retry_at and now < self._retry_at:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="rate_limited")
        try:
            return await self.summary.api.game_table(view, payload)
        except RateLimited as err:
            self._retry_at = now + timedelta(seconds=err.retry_after)
            error = "rate_limited"
        except InvalidAuth:
            self.entry.async_start_reauth(self.hass)
            error = "invalid_auth"
        except InvalidResponse:
            error = "invalid_response"
        except CannotConnect:
            error = "cannot_connect"
        except RulesForbidden:
            error = "rules_not_allowed"
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key=error)

    @staticmethod
    def _display(table: dict) -> dict:
        return {key: table.get(key) for key in (
            "game_id", "game_name", "game_url", "kit_url", "setup_steps", "shelf", "copy_tag", "started_at",
        )}

    async def async_command(self, command: str, values: dict[str, Any]) -> dict:
        if command == "agenda":
            calendar = self.summary.calendar_coordinator
            if calendar is None:
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key="table_command_unavailable")
            await calendar.async_refresh()
            if not calendar.last_update_success:
                raise HomeAssistantError(translation_domain=DOMAIN, translation_key="cannot_connect")
            now = dt_util.utcnow()
            date = next((item for item in calendar.data or [] if item.event.start >= now), None)
            if date is None:
                return {"event": None}
            packing = await calendar.packing(date) if values.get("with_packing") else None
            return {"event": {"title": date.event.summary, "starts_at": date.event.start.isoformat(),
                              "url": date.event.description, "packing": packing}}
        if command == "rules_result":
            task = self._rule_tasks.get(values["request_id"])
            if task is None:
                return {"status": "unavailable"}
            return task.result() if task.done() else {"status": "pending", "request_id": values["request_id"]}
        if command == "ask_rules":
            return await self._ask_rules(values)
        if command == "pick":
            return await self._read("game_picker", {
                key: value for key, value in values.items()
                if key in {"players", "max_minutes", "max_complexity", "title", "usernames", "owned_by"}
            })

        table_id = values["table"]
        async with self._lock:
            current = self._tables.get(table_id, {})
            if command == "show":
                return self._display(current)
            if command == "review":
                review = (
                    current.get("reviews", {}).get(values["review_id"])
                    if values.get("review_id") else current.get("review")
                )
                if review is None:
                    return {"review": None}
                link = await self._read("play_review", {
                    key: review[key] for key in ("session_id", "game_id", "started_at", "ended_at")
                })
                return {"review": {**review, "url": link.get("url")}}
            if command == "select" and current.get("game_id") == values["game_id"]:
                if values.get("copy_tag") and values["copy_tag"] != current.get("copy_tag"):
                    current = {**current, "shelf": values.get("shelf"), "copy_tag": values["copy_tag"]}
                    await self._save_and_publish(table_id, command, current)
                return self._display(current)
            if command == "select" and not current.get("started_at"):
                selected = {
                    **current, "game_id": values["game_id"], "game_name": values["game_name"],
                    "game_url": f"https://app.belovezem.com/game/{quote(values['game_id'], safe='')}",
                    "kit_url": None, "setup_steps": [], "shelf": values.get("shelf"), "copy_tag": values.get("copy_tag"),
                }
                await self._save_and_publish(table_id, command, selected)
                return self._display(selected)
            if command == "load_kit" and current.get("game_id"):
                query = {"game_id": current["game_id"]}
                if "players" in values:
                    query["players"] = values["players"]
                kit = await self._read("table_kit", query)
                selected = {**current, **{key: kit.get(key) for key in ("game_url", "kit_url", "setup_steps")}}
                await self._save_and_publish(table_id, command, selected)
                return self._display(selected)
            if command == "find" and current.get("game_id"):
                self._publish(table_id, command, current)
                return self._display(current)
            if command == "start" and current.get("started_at"):
                return self._display(current)
            if command == "start" and current.get("game_id"):
                started = {**current, "started_at": dt_util.utcnow().isoformat(), "session_id": str(uuid4())}
                await self._save_and_publish(table_id, command, started)
                return self._display(started)
            if command == "end" and current.get("started_at"):
                ended_at = dt_util.utcnow()
                started_at = datetime.fromisoformat(current["started_at"])
                review = {
                    "session_id": current["session_id"], "game_id": current["game_id"],
                    "game_name": current["game_name"], "started_at": current["started_at"],
                    "ended_at": ended_at.isoformat(),
                    "duration_minutes": max(0, int((ended_at - started_at).total_seconds() // 60)),
                }
                reviews = {**current.get("reviews", {}), review["session_id"]: review}
                await self._save_and_publish(table_id, command, {
                    **current, "started_at": None, "review": review, "reviews": reviews,
                })
                return {"review": review}
            if command == "end" and current.get("review"):
                return {"review": current["review"]}
            if command == "discard_review":
                reviews = dict(current.get("reviews", {}))
                review_id = values.get("review_id") or (current.get("review") or {}).get("session_id")
                reviews.pop(review_id, None)
                await self._save_and_publish(table_id, command, {
                    **current, "review": next(reversed(reviews.values()), None), "reviews": reviews,
                })
                return {}
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="table_command_unavailable")

    async def _ask_rules(self, values: dict) -> dict:
        table_id = values["table"]
        table = self._tables.get(table_id, {})
        game_id = table.get("game_id")
        if not game_id:
            return {"status": "needs_game"}
        if bool(values.get("question")) == bool(values.get("question_id")):
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="table_command_unavailable")
        payload = {"game_id": game_id, **{
            key: values[key] for key in ("question", "question_id", "locale") if key in values
        }}
        digest = hashlib.sha256(json.dumps([table_id, payload], sort_keys=True).encode()).hexdigest()
        task = self._rule_tasks.get(digest)
        if task is None:
            if len(self._rule_tasks) >= 24:
                finished = next((key for key, job in self._rule_tasks.items() if job.done()), None)
                if finished is None:
                    raise ServiceValidationError(translation_domain=DOMAIN, translation_key="rate_limited")
                self._rule_tasks.pop(finished)

            async def answer():
                try:
                    result = await self._read("table_rules", payload)
                except HomeAssistantError as err:
                    result = {"status": err.translation_key, "answer": "", "citations": []}
                result.update({"request_id": digest, "game_id": game_id, "game_name": table["game_name"]})
                self.hass.bus.async_fire("shelfshare_table_rules_ready", {
                    "entry_id": self.entry.entry_id, "request_id": digest, "table": table_id,
                })
                return result

            task = self.entry.async_create_background_task(self.hass, answer(), f"{DOMAIN} table rules")
            self._rule_tasks[digest] = task
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=2)
        except TimeoutError:
            return {"status": "pending", "request_id": digest, "game_id": game_id}

    async def _save_and_publish(self, table_id: str, command: str, table: dict) -> None:
        tables = {**self._tables, table_id: table}
        await self._store.async_save(tables)
        self._tables = tables
        self._publish(table_id, command, table)

    def _publish(self, table_id: str, command: str, table: dict) -> None:
        self.hass.bus.async_fire(TABLE_EVENT, {
            "entry_id": self.entry.entry_id, "table": table_id, "command": command, **self._display(table),
        })
