"""Private ready-hold, club loan, and personal loan reminders."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from yarl import URL

from .api import InvalidResponse
from .const import CONF_LENDING_REMINDERS, DOMAIN, EVENT_LENDING_REMINDER_DUE, LENDING_NOTICE_TYPES
from .coordinator import ShelfShareCoordinator, ShelfShareReadCoordinator, ShelfShareUpdateFailed
from .reminders import Reminders, ScheduledReminder

_EARLIEST = datetime.min.replace(tzinfo=UTC)
_NO_EXPIRY = datetime.max.replace(tzinfo=UTC)
_BEFORE_DEADLINE = timedelta(microseconds=1)


@dataclass(frozen=True)
class Loan:
    id: str
    status: str
    name: str
    library: str | None
    direction: str | None
    deadline: datetime
    url: str

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> Loan:
        try:
            loan_id = row["id"]
            status = row["status"]
            name = row["game_name"]
            library = row.get("library_name")
            direction = row.get("direction")
            deadline = datetime.fromisoformat(row["deadline"])
            url = URL(row["url"])
        except (KeyError, TypeError, ValueError) as err:
            raise InvalidResponse from err
        if (
            not isinstance(loan_id, str) or not loan_id
            or status not in ("ready", "loan", "personal")
            or not isinstance(name, str) or not name.strip()
            or (library is not None and not isinstance(library, str))
            or (status == "personal" and direction not in ("lent", "borrowed"))
            or deadline.tzinfo is None or url.scheme != "https" or not url.host
            or url.user or url.password
        ):
            raise InvalidResponse
        return cls(loan_id, status, name, library, direction, deadline.astimezone(UTC), str(url))


class LendingCoordinator(ShelfShareReadCoordinator[list[Loan]]):
    def __init__(self, hass: HomeAssistant, summary: ShelfShareCoordinator) -> None:
        super().__init__(hass, summary, "lending_reminders")

    async def _async_update_data(self) -> list[Loan]:
        options = self.entry.options.get(CONF_LENDING_REMINDERS, {})
        if not any(options.get(kind) for kind in LENDING_NOTICE_TYPES):
            return []

        async def fetch():
            return [Loan.from_row(row) for row in await self.api.lending_reminders()]

        try:
            return await self._read(fetch)
        except HomeAssistantError as err:
            raise ShelfShareUpdateFailed(
                translation_domain=DOMAIN, translation_key=err.translation_key
            ) from err


class LendingReminders(Reminders):
    def __init__(self, hass: HomeAssistant, summary: ShelfShareCoordinator) -> None:
        self.lending = LendingCoordinator(hass, summary)
        super().__init__(
            hass, summary.entry, self.lending, EVENT_LENDING_REMINDER_DUE, "lending_reminders"
        )

    def _notices(self) -> Iterator[tuple[str, Loan, ScheduledReminder]]:
        options = self.entry.options.get(CONF_LENDING_REMINDERS, {})
        for loan in self.lending.data or []:
            deadline = loan.deadline
            if loan.status == "ready":
                hours = options.get("pickup_hours", 0)
                pickup = deadline - timedelta(hours=hours) if hours else _EARLIEST
                candidates = (("pickup", pickup, deadline - _BEFORE_DEADLINE),)
            elif loan.status == "loan":
                before = deadline - timedelta(hours=options.get("club_due_hours", 24))
                candidates = (
                    ("club_due", before, deadline - _BEFORE_DEADLINE),
                    ("club_overdue", deadline, _NO_EXPIRY),
                )
            else:
                before = deadline - timedelta(hours=options.get("personal_hours", 0))
                candidates = (("personal", before, _NO_EXPIRY),)
            for kind, due, expires in candidates:
                if options.get(kind):
                    key = f"{kind}:{loan.id}:{deadline.isoformat()}"
                    yield kind, loan, ScheduledReminder(key, due, expires)

    def _scheduled(self) -> Iterator[ScheduledReminder]:
        return (notice for _, _, notice in self._notices())

    async def async_details(self, reminder: str) -> dict[str, Any]:
        if self._ready(reminder):
            await self.lending.async_refresh()
            if self._ready(reminder):
                kind, loan, _ = next(item for item in self._notices() if item[2].key == reminder)
                return {
                    "kind": kind,
                    "game_name": loan.name,
                    "library_name": loan.library,
                    "direction": loan.direction,
                    "deadline": loan.deadline.isoformat(),
                    "url": loan.url,
                    "notification_id": self._notification_id(reminder),
                }
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="reminder_unavailable")
