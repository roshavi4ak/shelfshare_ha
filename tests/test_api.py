import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import ClientConnectionError

from custom_components.shelfshare.api import (
    ActionForbidden,
    CannotConnect,
    InvalidAuth,
    InvalidResponse,
    RateLimited,
    ShelfShareApi,
)


def api_response(body, status=200, headers=None):
    response = MagicMock(status=status, headers=headers or {})
    response.json = AsyncMock(return_value=body)
    session = MagicMock()
    session.request.return_value.__aenter__ = AsyncMock(return_value=response)
    session.request.return_value.__aexit__ = AsyncMock(return_value=False)
    return (
        ShelfShareApi(session, "https://example.com", "secret-key"),
        session,
        response,
    )


async def test_valid_summary_and_redirect_protection(summary):
    api, session, _ = api_response(summary)
    assert await api.summary() == summary
    assert session.request.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize("failure", ["count", "identity", "timestamp"])
async def test_partial_payload_never_becomes_healthy(summary, failure):
    if failure == "count":
        summary["summary"].pop("collection_games_count")
    if failure == "identity":
        summary["user"] = {"id": ""}
    if failure == "timestamp":
        summary["generated_at"] = "2026-10-28T10:00:00"
    api, _, _ = api_response(summary)
    with pytest.raises(InvalidResponse):
        await api.summary()


@pytest.mark.parametrize("status", [401, 403])
async def test_revoked_credentials_start_auth_recovery(status):
    api, _, _ = api_response({"error": "secret-key must not appear"}, status)
    with pytest.raises(InvalidAuth) as err:
        await api.summary()
    assert "secret-key" not in str(err.value)


async def test_read_only_actions_do_not_invalidate_reads():
    api, _, _ = api_response({"error": "Missing required scope: actions_write"}, 403)
    with pytest.raises(ActionForbidden):
        await api.action({"action": "mark_notification_read"})


async def test_rate_limit_has_bounded_retry_after():
    api, _, _ = api_response({}, 429, {"Retry-After": "999999"})
    with pytest.raises(RateLimited) as err:
        await api.summary()
    assert err.value.retry_after == 3600


@pytest.mark.parametrize(
    "failure", [asyncio.TimeoutError(), ClientConnectionError("secret-key")]
)
async def test_transport_errors_are_safe_and_retryable(failure):
    api, session, _ = api_response({})
    session.request.return_value.__aenter__.side_effect = failure
    with pytest.raises(CannotConnect) as err:
        await api.summary()
    assert "secret-key" not in str(err.value)


async def test_non_json_error_is_safe():
    api, _, response = api_response({}, 503)
    response.json.side_effect = ValueError("secret-key")
    with pytest.raises(CannotConnect) as err:
        await api.summary()
    assert "secret-key" not in str(err.value)


async def test_calendar_follows_pages_and_deduplicates_overlapping_windows():
    api, session, response = api_response({})
    start = datetime(2026, 12, 5, tzinfo=UTC)
    first_page = [{"event_id": str(i)} for i in range(100)]
    spanning = {"event_id": "series", "occurrence_id": "date"}
    response.json.side_effect = [
        {"items": first_page, "next_offset": 100},
        {"items": [spanning], "next_offset": None},
        {"items": [spanning], "next_offset": None},
    ]
    assert await api.calendar(start, start + timedelta(days=63)) == [*first_page, spanning]
    requests = [call.kwargs["json"] for call in session.request.call_args_list]
    assert [request["offset"] for request in requests] == [0, 100, 0]
    assert requests[0]["until"] == requests[2]["from"]


async def test_calendar_rejects_a_non_advancing_page():
    api, _, _ = api_response({"items": [], "next_offset": 0})
    start = datetime(2026, 12, 5, tzinfo=UTC)
    with pytest.raises(InvalidResponse):
        await api.calendar(start, start + timedelta(days=1))
