"""Scoped ShelfShare API with credential-safe errors."""

from __future__ import annotations

import asyncio
import ipaddress
from datetime import UTC, datetime, timedelta
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from yarl import URL

from .const import ACTION_PATH, DIAGNOSTICS_PATH, SUMMARY_PATH

SUMMARY_KEYS = (
    "upcoming_events_count",
    "lent_out_active_count",
    "borrowed_active_count",
    "collection_games_count",
    "libraries_count",
    "owned_libraries_count",
    "unread_notifications_count",
    "actionable_notifications_count",
)


class CannotConnect(Exception):
    """Transport/server failure; never retain remote bodies or credentials."""


class InvalidAuth(Exception):
    """Invalid, revoked, expired or insufficiently scoped read credential."""


class ActionForbidden(Exception):
    """A read-only key cannot perform an action."""


class RulesForbidden(Exception):
    """The key has no Rules Assistant permission."""


class InvalidResponse(Exception):
    """Unexpected API contract."""


class ConfirmationRequired(Exception):
    """A consequential decision requires confirmation in ShelfShare."""


class RateLimited(Exception):
    """Bounded Retry-After backoff without blocking the event loop."""

    def __init__(self, retry_after: int = 60) -> None:
        self.retry_after = max(30, min(3600, retry_after))
        super().__init__("rate_limited")


def normalize_base_url(value: str) -> str:
    url = URL(value.strip())
    if not url.host or url.user or url.password or url.query_string or url.fragment:
        raise ValueError("invalid_url")
    if url.scheme != "https":
        try:
            local = ipaddress.ip_address(url.host).is_private
        except ValueError:
            local = url.host == "localhost" or url.host.endswith(".local")
        if url.scheme != "http" or not local:
            raise ValueError("invalid_url")
    return str(url).rstrip("/")


def account_unique_id(base_url: str, account_id: str) -> str:
    return f"{normalize_base_url(base_url)}|{account_id}"


class ShelfShareApi:
    def __init__(self, session: ClientSession, base_url: str, api_key: str) -> None:
        self._session = session
        self.base_url = normalize_base_url(base_url)
        self._api_key = api_key.strip()

    async def _request(
        self, path: str, payload: dict[str, Any] | None = None, *, timeout: int = 20
    ) -> dict[str, Any]:
        try:
            async with self._session.request(
                "GET" if payload is None else "POST",
                f"{self.base_url}{path}",
                headers={
                    "x-shelfshare-api-key": self._api_key,
                    "Authorization": f"Bearer {self._api_key}",
                    "apikey": self._api_key,
                },
                json=payload,
                timeout=ClientTimeout(total=timeout),
                allow_redirects=False,
            ) as response:
                if response.status == 429:
                    retry = response.headers.get("Retry-After", "60")
                    raise RateLimited(int(retry) if retry.isdigit() else 60)
                try:
                    body = await response.json(content_type=None)
                except (ValueError, UnicodeError) as err:
                    if response.status in (401, 403):
                        raise InvalidAuth from err
                    if response.status >= 400:
                        raise CannotConnect from err
                    raise InvalidResponse from err
                if response.status == 401:
                    raise InvalidAuth
                if response.status == 403:
                    if (
                        isinstance(body, dict)
                        and body.get("error") == "Missing required scope: actions_write"
                    ):
                        raise ActionForbidden
                    if isinstance(body, dict) and body.get("error") == "Missing required scope: rules_read":
                        raise RulesForbidden
                    raise InvalidAuth
                if response.status == 409 and path == ACTION_PATH:
                    raise ConfirmationRequired
                if response.status != 200:
                    raise CannotConnect
                if not isinstance(body, dict):
                    raise InvalidResponse
                return body
        except (ClientError, asyncio.TimeoutError) as err:
            raise CannotConnect from err

    async def summary(self) -> dict[str, Any]:
        body = await self._request(SUMMARY_PATH)
        summary, user = body.get("summary"), body.get("user")
        if not isinstance(summary, dict) or any(
            type(summary.get(key)) is not int or summary[key] < 0
            for key in SUMMARY_KEYS
        ):
            raise InvalidResponse
        if (
            not isinstance(user, dict)
            or not isinstance(user.get("id"), str)
            or not user["id"].strip()
        ):
            raise InvalidResponse
        try:
            generated = datetime.fromisoformat(
                body["generated_at"].replace("Z", "+00:00")
            )
        except (KeyError, TypeError, ValueError, AttributeError) as err:
            raise InvalidResponse from err
        if generated.tzinfo is None:
            raise InvalidResponse
        return body

    async def action(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request(ACTION_PATH, payload)

    async def calendar(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Fetch all pages and split HA's larger windows into supported requests."""
        cursor = start.astimezone(UTC)
        end = end.astimezone(UTC)
        events = {}
        while cursor < end:
            until = min(cursor + timedelta(days=62), end)
            offset = 0
            while True:
                page = await self._request(
                    f"{SUMMARY_PATH}?view=calendar",
                    {
                        "from": cursor.isoformat(),
                        "until": until.isoformat(),
                        "offset": offset,
                    },
                )
                items = page.get("items")
                if (
                    not isinstance(items, list)
                    or len(items) > 100
                    or "next_offset" not in page
                ):
                    raise InvalidResponse
                for item in items:
                    if not isinstance(item, dict) or not isinstance(
                        item.get("event_id"), str
                    ):
                        raise InvalidResponse
                    occurrence = item.get("occurrence_id")
                    if occurrence is not None and not isinstance(occurrence, str):
                        raise InvalidResponse
                    events[(item["event_id"], occurrence)] = item
                next_offset = page["next_offset"]
                if next_offset is None:
                    break
                if (
                    type(next_offset) is not int
                    or len(items) != 100
                    or next_offset != offset + len(items)
                ):
                    raise InvalidResponse
                offset = next_offset
            cursor = until
        return list(events.values())

    async def calendar_packing(
        self, event_id: str, occurrence_id: str | None, start: datetime
    ) -> dict[str, Any] | None:
        response = await self._request(
            f"{SUMMARY_PATH}?view=calendar_packing",
            {"event_id": event_id, "occurrence_id": occurrence_id, "starts_at": start.isoformat()},
        )
        if "packing" not in response:
            raise InvalidResponse
        packing = response["packing"]
        if packing is not None and (
            not isinstance(packing, dict)
            or not isinstance(packing.get("title"), str)
            or (packing.get("venue") is not None and not isinstance(packing["venue"], str))
            or packing.get("event_games_scope") not in ("event", "series")
            or any(
                not isinstance(packing.get(key), list)
                or not all(isinstance(item, str) for item in packing[key])
                for key in ("event_games", "table_games")
            )
        ):
            raise InvalidResponse
        return packing

    async def diagnostics(self) -> dict[str, Any]:
        return await self._request(DIAGNOSTICS_PATH)

    async def lending_reminders(self) -> list[dict[str, Any]]:
        response = await self._request(f"{SUMMARY_PATH}?view=lending_reminders")
        items = response.get("items")
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise InvalidResponse
        return items

    async def event_observations(self, dates: list[dict]) -> list[dict]:
        observations = []
        for offset in range(0, len(dates), 100):
            batch = await self._request(
                f"{SUMMARY_PATH}?view=event_observations", {"dates": dates[offset:offset + 100]}
            )
            items = batch.get("items")
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                raise InvalidResponse
            observations.extend(items)
        return observations

    async def game_table(self, view: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            f"{SUMMARY_PATH}?view={view}", payload, timeout=130 if view == "table_rules" else 20
        )
