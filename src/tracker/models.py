"""Task records and the priority vocabulary used across the app."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

STATUS_OPEN = "open"
STATUS_DONE = "done"
STATUSES = (STATUS_OPEN, STATUS_DONE)

PRIORITY_HIGH = 1
PRIORITY_MEDIUM = 2
PRIORITY_LOW = 3
PRIORITIES = (PRIORITY_HIGH, PRIORITY_MEDIUM, PRIORITY_LOW)

PRIORITY_NAMES = {
    PRIORITY_HIGH: "high",
    PRIORITY_MEDIUM: "medium",
    PRIORITY_LOW: "low",
}
PRIORITY_VALUES = {name: value for value, name in PRIORITY_NAMES.items()}

DEFAULT_PRIORITY = PRIORITY_MEDIUM

# How far ahead the "week" due filter looks.
DUE_WEEK_DAYS = 7

_DUE_PATTERN = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?$"
)


class _Unset:
    """Sentinel telling an explicit null apart from an omitted field."""

    def __repr__(self) -> str:
        return "UNSET"


UNSET = _Unset()


class ValidationError(ValueError):
    """Raised when user-supplied task data does not pass validation."""


def utc_now() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def utc_today() -> str:
    """Return today's UTC date as `YYYY-MM-DD`."""
    return datetime.now(timezone.utc).date().isoformat()


def parse_due(value: str | None | object) -> str | None:
    """Normalise a due date to an ISO-8601 string, or None when unset.

    Accepts `YYYY-MM-DD` and `YYYY-MM-DDTHH:MM[:SS]` (a space may stand in
    for the `T`), plus the keywords `today`, `tomorrow` and `none`.
    """
    if value is None or value is UNSET:
        return None
    if isinstance(value, str) and not value.strip():
        return None

    text = str(value).strip()
    lowered = text.lower()
    if lowered in ("none", "null"):
        return None
    if lowered == "today":
        return utc_today()
    if lowered == "tomorrow":
        tomorrow = datetime.now(timezone.utc).date() + timedelta(days=1)
        return tomorrow.isoformat()

    match = _DUE_PATTERN.match(text)
    if not match:
        raise ValidationError(
            f"due date must be YYYY-MM-DD or YYYY-MM-DDTHH:MM, got {value!r}"
        )

    year, month, day, hour, minute, second = match.groups()
    try:
        due_day = date(int(year), int(month), int(day))
    except ValueError as exc:
        raise ValidationError(f"due date is not a real date: {value!r}") from exc

    if hour is None:
        return due_day.isoformat()

    try:
        moment = datetime(
            due_day.year, due_day.month, due_day.day, int(hour), int(minute), int(second or 0)
        )
    except ValueError as exc:
        raise ValidationError(f"due time is not valid: {value!r}") from exc
    return moment.isoformat(timespec="minutes")


def parse_priority(value: int | str) -> int:
    """Coerce `value` to a priority code, accepting names as well as numbers."""
    if isinstance(value, int):
        if value in PRIORITIES:
            return value
        raise ValidationError(f"priority must be 1-3, got {value}")

    text = str(value).strip().lower()
    if text in PRIORITY_VALUES:
        return PRIORITY_VALUES[text]
    if text.isdigit() and int(text) in PRIORITIES:
        return int(text)
    raise ValidationError(f"priority must be one of {sorted(PRIORITY_NAMES.values())}, got {value!r}")


def parse_status(value: str) -> str:
    """Coerce `value` to a valid status string."""
    text = str(value).strip().lower()
    if text not in STATUSES:
        raise ValidationError(f"status must be one of {list(STATUSES)}, got {value!r}")
    return text


@dataclass(frozen=True)
class Task:
    """A single tracked task."""

    id: int
    title: str
    notes: str
    status: str
    priority: int
    created_at: str
    updated_at: str
    completed_at: str | None = None
    due_at: str | None = None
    deleted_at: str | None = None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Task":
        return cls(
            id=row["id"],
            title=row["title"],
            notes=row["notes"],
            status=row["status"],
            priority=row["priority"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            completed_at=row["completed_at"],
            due_at=row["due_at"],
            deleted_at=row["deleted_at"],
        )

    @property
    def priority_name(self) -> str:
        return PRIORITY_NAMES[self.priority]

    @property
    def is_done(self) -> bool:
        return self.status == STATUS_DONE

    @property
    def is_deleted(self) -> bool:
        """True when the task has been deleted but is still recoverable."""
        return self.deleted_at is not None

    @property
    def due_date(self) -> str | None:
        """The calendar date the task is due, as `YYYY-MM-DD`.

        A due timestamp contributes only its date part.
        """
        return self.due_at[:10] if self.due_at else None

    @property
    def is_due_today(self) -> bool:
        """True when the task is due today and still open."""
        return not self.is_done and not self.is_deleted and self.due_date == utc_today()

    @property
    def is_overdue(self) -> bool:
        """True when the task is still open and its due date has passed.

        A date-only due date counts as overdue the day *after* it, so a task
        due today is never overdue.
        """
        if self.is_done or self.is_deleted or not self.due_at:
            return False
        due_date = self.due_date
        if len(self.due_at) <= len("YYYY-MM-DD"):
            return due_date < utc_today()
        return self.due_at < utc_now()

    def to_dict(self) -> dict:
        """Return a JSON-serialisable representation."""
        return {
            "id": self.id,
            "title": self.title,
            "notes": self.notes,
            "status": self.status,
            "priority": self.priority,
            "priority_name": self.priority_name,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "completed_at": self.completed_at,
            "due_at": self.due_at,
            "due_date": self.due_date,
            "is_overdue": self.is_overdue,
            "is_due_today": self.is_due_today,
            "deleted_at": self.deleted_at,
            "is_deleted": self.is_deleted,
        }
