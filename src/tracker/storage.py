"""SQLite-backed storage for tasks."""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import (
    DEFAULT_PRIORITY,
    DUE_WEEK_DAYS,
    PRIORITY_NAMES,
    STATUS_DONE,
    STATUS_OPEN,
    UNSET,
    Task,
    ValidationError,
    parse_due,
    parse_priority,
    parse_status,
    utc_now,
    utc_today,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    title        TEXT    NOT NULL,
    notes        TEXT    NOT NULL DEFAULT '',
    status       TEXT    NOT NULL DEFAULT 'open',
    priority     INTEGER NOT NULL DEFAULT 2,
    created_at   TEXT    NOT NULL,
    updated_at   TEXT    NOT NULL,
    completed_at TEXT,
    due_at       TEXT,
    deleted_at   TEXT
);
"""

# Indexes are created after the migration, because an index over a column that
# a pre-existing database does not have yet would fail to build.
INDEXES = """
CREATE INDEX IF NOT EXISTS idx_tasks_status   ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_priority ON tasks(priority);
CREATE INDEX IF NOT EXISTS idx_tasks_due      ON tasks(due_at);
CREATE INDEX IF NOT EXISTS idx_tasks_deleted  ON tasks(deleted_at);
"""

MAX_TITLE_LENGTH = 200
MAX_NOTES_LENGTH = 4000

# The `due` filter vocabulary exposed by the store, the CLI and the API.
DUE_FILTERS = ("overdue", "today", "week", "none", "any")


def _unique_ids(task_ids: list[int]) -> list[int]:
    """Return the ids with duplicates removed, in ascending order.

    Sorting keeps the SQL bind order deterministic, which makes the
    behaviour easier to reason about when a caller passes the same id
    twice.
    """
    return sorted({int(task_id) for task_id in task_ids})


# A date-only due date means "due that day", which is the end of that
# day. Sorting on the raw string would place it before a task due later
# the same day, so a bare date is pushed to the end of its own day.
_DUE_SORT_KEY = "CASE WHEN length(due_at) = 10 THEN due_at || 'T23:59' ELSE due_at END"


class TaskStore:
    """CRUD operations over the tasks table.

    The store owns a single connection guarded by a lock, because the web UI
    serves each request on its own thread. Call :meth:`close` when finished.
    """

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self._migrate()

    def _migrate(self) -> None:
        with self._lock:
            self.conn.executescript(SCHEMA)
            self._add_missing_columns()
            self.conn.executescript(INDEXES)
            self.conn.commit()

    def _add_missing_columns(self) -> None:
        """Bring an older database up to the current schema.

        `CREATE TABLE IF NOT EXISTS` is a no-op for a table that already
        exists, so a database created before `due_at` existed would keep its
        old shape and every query mentioning that column would fail.
        """
        existing = {
            row["name"]
            for row in self.conn.execute("PRAGMA table_info(tasks)").fetchall()
        }
        if "due_at" not in existing:
            self.conn.execute("ALTER TABLE tasks ADD COLUMN due_at TEXT")
        if "deleted_at" not in existing:
            self.conn.execute("ALTER TABLE tasks ADD COLUMN deleted_at TEXT")

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def __enter__(self) -> "TaskStore":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    @staticmethod
    def _clean_title(title: str) -> str:
        text = " ".join(str(title).split())
        if not text:
            raise ValidationError("title must not be empty")
        if len(text) > MAX_TITLE_LENGTH:
            raise ValidationError(f"title must be at most {MAX_TITLE_LENGTH} characters")
        return text

    @staticmethod
    def _clean_notes(notes: str) -> str:
        text = str(notes or "").strip()
        if len(text) > MAX_NOTES_LENGTH:
            raise ValidationError(f"notes must be at most {MAX_NOTES_LENGTH} characters")
        return text

    def add(
        self,
        title: str,
        notes: str = "",
        priority: int | str = DEFAULT_PRIORITY,
        due_at: str | None | object = None,
    ) -> Task:
        """Insert a task and return it."""
        clean_title = self._clean_title(title)
        clean_notes = self._clean_notes(notes)
        clean_priority = parse_priority(priority)
        clean_due = None if due_at is UNSET else parse_due(due_at)
        now = utc_now()

        with self._lock:
            cursor = self.conn.execute(
                "INSERT INTO tasks (title, notes, status, priority, created_at, updated_at, due_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    clean_title,
                    clean_notes,
                    STATUS_OPEN,
                    clean_priority,
                    now,
                    now,
                    clean_due,
                ),
            )
            self.conn.commit()
            task_id = cursor.lastrowid
        return self.get(task_id)

    def get(self, task_id: int, *, include_deleted: bool = False) -> Task | None:
        """Return the task with `task_id`, or None if it does not exist.

        Deleted tasks are hidden unless `include_deleted` is set, so a
        deleted task looks gone to everything except the trash.
        """
        sql = "SELECT * FROM tasks WHERE id = ?"
        if not include_deleted:
            sql += " AND deleted_at IS NULL"
        with self._lock:
            row = self.conn.execute(sql, (task_id,)).fetchone()
        return Task.from_row(row) if row else None

    def require(self, task_id: int) -> Task:
        """Return the task with `task_id` or raise ValidationError."""
        task = self.get(task_id)
        if task is None:
            raise ValidationError(f"no task with id {task_id}")
        return task

    def update(
        self,
        task_id: int,
        *,
        title: str | None = None,
        notes: str | None = None,
        priority: int | str | None = None,
        status: str | None = None,
        due_at: str | None | object = UNSET,
    ) -> Task:
        """Update the given fields of a task. Unset fields are left alone.

        `due_at` distinguishes three states: omitted (leave alone), `None`
        (clear the due date) and a value (set it).
        """
        current = self.require(task_id)
        fields: list[str] = []
        values: list[object] = []

        if title is not None:
            fields.append("title = ?")
            values.append(self._clean_title(title))
        if notes is not None:
            fields.append("notes = ?")
            values.append(self._clean_notes(notes))
        if priority is not None:
            fields.append("priority = ?")
            values.append(parse_priority(priority))
        if status is not None:
            clean_status = parse_status(status)
            fields.append("status = ?")
            values.append(clean_status)
            if clean_status == STATUS_DONE and current.status != STATUS_DONE:
                fields.append("completed_at = ?")
                values.append(utc_now())
            elif clean_status == STATUS_OPEN and current.status == STATUS_DONE:
                fields.append("completed_at = NULL")
        if due_at is not UNSET:
            fields.append("due_at = ?")
            values.append(parse_due(None if due_at is None else str(due_at)))

        if not fields:
            return current

        fields.append("updated_at = ?")
        values.append(utc_now())
        values.append(task_id)
        with self._lock:
            self.conn.execute(
                f"UPDATE tasks SET {', '.join(fields)} WHERE id = ?", values
            )
            self.conn.commit()
        return self.require(task_id)

    def complete(self, task_id: int) -> Task:
        """Mark a task done."""
        return self.update(task_id, status=STATUS_DONE)

    def reopen(self, task_id: int) -> Task:
        """Mark a task open again."""
        return self.update(task_id, status=STATUS_OPEN)

    def delete(self, task_id: int) -> bool:
        """Move a task to the trash. Returns True if a task was deleted.

        The row is kept so the delete can be undone; :meth:`purge` removes
        it for good.
        """
        with self._lock:
            cursor = self.conn.execute(
                "UPDATE tasks SET deleted_at = ?, updated_at = ?"
                " WHERE id = ? AND deleted_at IS NULL",
                (utc_now(), utc_now(), task_id),
            )
            self.conn.commit()
            return cursor.rowcount > 0

    def restore(self, task_id: int) -> Task:
        """Bring a deleted task back. Raises ValidationError if it is not in the trash."""
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND deleted_at IS NOT NULL",
                (task_id,),
            ).fetchone()
            if row is None:
                raise ValidationError(f"no deleted task with id {task_id}")
            self.conn.execute(
                "UPDATE tasks SET deleted_at = NULL, updated_at = ? WHERE id = ?",
                (utc_now(), task_id),
            )
            self.conn.commit()
        return self.get(task_id)

    def purge(self, task_id: int) -> bool:
        """Remove a task permanently. Returns True if a row was removed."""
        with self._lock:
            cursor = self.conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            self.conn.commit()
            return cursor.rowcount > 0

    def trash(self) -> list[Task]:
        """Return the deleted tasks, newest delete first."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM tasks WHERE deleted_at IS NOT NULL"
                " ORDER BY deleted_at DESC, id DESC"
            ).fetchall()
        return [Task.from_row(row) for row in rows]

    def empty_trash(self) -> list[Task]:
        """Remove every deleted task and return the ones that were removed."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM tasks WHERE deleted_at IS NOT NULL ORDER BY id"
            ).fetchall()
            self.conn.execute("DELETE FROM tasks WHERE deleted_at IS NOT NULL")
            self.conn.commit()
        return [Task.from_row(row) for row in rows]

    def bulk_update(
        self,
        task_ids: list[int],
        *,
        status: str | None = None,
        priority: int | str | None = None,
        due_at: str | None | object = UNSET,
    ) -> list[Task]:
        """Apply the same change to several tasks in one transaction.

        Ids that do not exist are skipped rather than raising, so a bulk
        operation over a stale id list still handles the rest.
        """
        ids = _unique_ids(task_ids)
        if not ids:
            return []

        fields: list[str] = []
        values: list[object] = []
        if status is not None:
            clean_status = parse_status(status)
            fields.append("status = ?")
            values.append(clean_status)
        if priority is not None:
            fields.append("priority = ?")
            values.append(parse_priority(priority))
        if due_at is not UNSET:
            fields.append("due_at = ?")
            values.append(parse_due(None if due_at is None else str(due_at)))

        if not fields:
            return []

        if status is not None:
            # Completing stamps a completion time, but only on tasks that
            # were not already done. Reopening clears it outright.
            if clean_status == STATUS_DONE:
                fields.append(
                    "completed_at = CASE WHEN status != 'done' THEN ? ELSE completed_at END"
                )
                values.append(utc_now())
            else:
                fields.append("completed_at = NULL")

        fields.append("updated_at = ?")
        values.append(utc_now())

        placeholders = ", ".join("?" for _ in ids)
        with self._lock:
            self.conn.execute(
                f"UPDATE tasks SET {', '.join(fields)}"
                f" WHERE id IN ({placeholders}) AND deleted_at IS NULL",
                values + ids,
            )
            self.conn.commit()
            rows = self.conn.execute(
                f"SELECT * FROM tasks WHERE id IN ({placeholders})"
                " AND deleted_at IS NULL ORDER BY id",
                ids,
            ).fetchall()
        return [Task.from_row(row) for row in rows]

    def bulk_delete(self, task_ids: list[int]) -> list[Task]:
        """Move several tasks to the trash in one transaction.

        Returns the tasks that were actually deleted, so the caller can
        report exactly what went away.
        """
        ids = _unique_ids(task_ids)
        if not ids:
            return []
        placeholders = ", ".join("?" for _ in ids)
        with self._lock:
            rows = self.conn.execute(
                f"SELECT * FROM tasks WHERE id IN ({placeholders})"
                " AND deleted_at IS NULL ORDER BY id",
                ids,
            ).fetchall()
            now = utc_now()
            self.conn.execute(
                f"UPDATE tasks SET deleted_at = ?, updated_at = ?"
                f" WHERE id IN ({placeholders}) AND deleted_at IS NULL",
                [now, now] + ids,
            )
            self.conn.commit()
        return [Task.from_row(row) for row in rows]

    def bulk_restore(self, task_ids: list[int]) -> list[Task]:
        """Bring several deleted tasks back in one transaction."""
        ids = _unique_ids(task_ids)
        if not ids:
            return []
        placeholders = ", ".join("?" for _ in ids)
        with self._lock:
            rows = self.conn.execute(
                f"SELECT * FROM tasks WHERE id IN ({placeholders})"
                " AND deleted_at IS NOT NULL ORDER BY id",
                ids,
            ).fetchall()
            self.conn.execute(
                f"UPDATE tasks SET deleted_at = NULL, updated_at = ?"
                f" WHERE id IN ({placeholders}) AND deleted_at IS NOT NULL",
                [utc_now()] + ids,
            )
            self.conn.commit()
        return [Task.from_row(row) for row in rows]

    def bulk_purge(self, task_ids: list[int]) -> list[Task]:
        """Remove several tasks permanently in one transaction."""
        ids = _unique_ids(task_ids)
        if not ids:
            return []
        placeholders = ", ".join("?" for _ in ids)
        with self._lock:
            rows = self.conn.execute(
                f"SELECT * FROM tasks WHERE id IN ({placeholders}) ORDER BY id",
                ids,
            ).fetchall()
            self.conn.execute(
                f"DELETE FROM tasks WHERE id IN ({placeholders})", ids
            )
            self.conn.commit()
        return [Task.from_row(row) for row in rows]

    def list(
        self,
        *,
        status: str | None = None,
        priority: int | str | None = None,
        search: str | None = None,
        due: str | None = None,
    ) -> list[Task]:
        """Return tasks matching the filters.

        Ordering is by due date (soonest first, undated last) and then by
        priority and id, so a due date always outranks a priority.
        """
        clauses: list[str] = ["deleted_at IS NULL"]
        values: list[object] = []

        if status is not None:
            clauses.append("status = ?")
            values.append(parse_status(status))
        if priority is not None:
            clauses.append("priority = ?")
            values.append(parse_priority(priority))
        if search:
            # Each word must appear somewhere in the title or notes. A
            # single `LIKE '%a b%'` would only match that exact substring.
            for word in search.split():
                clauses.append("(title LIKE ? OR notes LIKE ?)")
                pattern = f"%{word}%"
                values.extend([pattern, pattern])
        if due:
            clauses.append(self._due_clause(due))
            values.extend(self._due_values(due))

        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self.conn.execute(
                f"SELECT * FROM tasks{where}"
                f" ORDER BY due_at IS NULL ASC, {_DUE_SORT_KEY} ASC,"
                " priority ASC, id ASC",
                values,
            ).fetchall()
        return [Task.from_row(row) for row in rows]

    @staticmethod
    def _due_clause(due: str) -> str:
        """Return the SQL fragment implementing a `due` filter."""
        key = str(due).strip().lower()
        if key == "any":
            return "1 = 1"
        if key == "none":
            return "due_at IS NULL"
        if key == "overdue":
            return (
                "status != 'done' AND due_at IS NOT NULL AND ("
                " (length(due_at) = 10 AND due_at < ?)"
                " OR (length(due_at) > 10 AND due_at < ?))"
            )
        if key == "today":
            return (
                "status != 'done' AND due_at IS NOT NULL"
                " AND substr(due_at, 1, 10) = ?"
            )
        if key == "week":
            return (
                "status != 'done' AND due_at IS NOT NULL"
                " AND substr(due_at, 1, 10) BETWEEN ? AND ?"
            )
        raise ValidationError(
            f"due filter must be one of {list(DUE_FILTERS)}, got {due!r}"
        )

    @staticmethod
    def _due_values(due: str) -> list[object]:
        """Return the bind values for the fragment from `_due_clause`."""
        key = str(due).strip().lower()
        today = utc_today()
        if key == "overdue":
            return [today, utc_now()]
        if key == "today":
            return [today]
        if key == "week":
            horizon = (
                datetime.now(timezone.utc).date() + timedelta(days=DUE_WEEK_DAYS)
            ).isoformat()
            return [today, horizon]
        return []

    def counts(self) -> dict[str, int]:
        """Return task counts bucketed by status and by priority."""
        by_status = {
            STATUS_OPEN: 0,
            STATUS_DONE: 0,
        }
        by_priority = {name: 0 for name in ("high", "medium", "low")}
        with self._lock:
            for row in self.conn.execute(
                "SELECT status, COUNT(*) AS n FROM tasks"
                " WHERE deleted_at IS NULL GROUP BY status"
            ):
                by_status[row["status"]] = row["n"]

            for row in self.conn.execute(
                "SELECT priority, COUNT(*) AS n FROM tasks"
                " WHERE deleted_at IS NULL GROUP BY priority"
            ):
                by_priority[PRIORITY_NAMES.get(row["priority"], "medium")] = row["n"]

        return {
            "total": sum(by_status.values()),
            "open": by_status[STATUS_OPEN],
            "done": by_status[STATUS_DONE],
            "by_priority": by_priority,
            "by_due": self.due_counts(),
            "trashed": self.trash_count(),
        }

    def trash_count(self) -> int:
        """Return the number of tasks in the trash."""
        with self._lock:
            row = self.conn.execute(
                "SELECT COUNT(*) AS n FROM tasks WHERE deleted_at IS NOT NULL"
            ).fetchone()
        return row["n"]

    def due_counts(self) -> dict[str, int]:
        """Count open tasks by due status: overdue, today, week and undated.

        Each bucket is counted with the same SQL fragment that the `due`
        filter of the same name uses, so a count and the number of tasks
        its filter returns can never disagree.
        """
        counts: dict[str, int] = {}
        with self._lock:
            for key in ("overdue", "today", "week", "none"):
                clause = self._due_clause(key)
                values = self._due_values(key)
                row = self.conn.execute(
                    f"SELECT COUNT(*) AS n FROM tasks"
                    f" WHERE deleted_at IS NULL AND {clause}",
                    values,
                ).fetchone()
                counts[key] = row["n"]
        return counts
