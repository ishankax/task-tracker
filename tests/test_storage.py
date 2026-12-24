"""Tests for tracker.storage and tracker.models."""

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from tracker.models import (
    PRIORITY_HIGH,
    PRIORITY_LOW,
    PRIORITY_MEDIUM,
    STATUS_DONE,
    STATUS_OPEN,
    ValidationError,
    parse_due,
    parse_priority,
    parse_status,
    utc_today,
)
from tracker.storage import TaskStore


class TestPriorityParsing(unittest.TestCase):
    def test_accepts_names(self):
        self.assertEqual(parse_priority("high"), PRIORITY_HIGH)
        self.assertEqual(parse_priority("MEDIUM"), PRIORITY_MEDIUM)
        self.assertEqual(parse_priority(" low "), PRIORITY_LOW)

    def test_accepts_numbers(self):
        self.assertEqual(parse_priority(1), PRIORITY_HIGH)
        self.assertEqual(parse_priority("2"), PRIORITY_MEDIUM)
        self.assertEqual(parse_priority(3), PRIORITY_LOW)

    def test_rejects_unknown(self):
        with self.assertRaises(ValidationError):
            parse_priority("urgent")
        with self.assertRaises(ValidationError):
            parse_priority(9)


class TestStatusParsing(unittest.TestCase):
    def test_accepts_valid(self):
        self.assertEqual(parse_status("open"), STATUS_OPEN)
        self.assertEqual(parse_status("DONE"), STATUS_DONE)

    def test_rejects_invalid(self):
        with self.assertRaises(ValidationError):
            parse_status("archived")


class TestDueParsing(unittest.TestCase):
    def test_accepts_plain_date(self):
        self.assertEqual(parse_due("2026-03-04"), "2026-03-04")

    def test_accepts_date_and_time(self):
        self.assertEqual(parse_due("2026-03-04T09:30"), "2026-03-04T09:30")
        self.assertEqual(parse_due("2026-03-04T09:30:15"), "2026-03-04T09:30")

    def test_accepts_space_separator(self):
        self.assertEqual(parse_due("2026-03-04 09:30"), "2026-03-04T09:30")

    def test_accepts_keywords(self):
        self.assertEqual(parse_due("today"), utc_today())
        tomorrow = (
            datetime.now(timezone.utc).date() + timedelta(days=1)
        ).isoformat()
        self.assertEqual(parse_due("tomorrow"), tomorrow)

    def test_blank_and_none_are_unset(self):
        self.assertIsNone(parse_due(None))
        self.assertIsNone(parse_due(""))
        self.assertIsNone(parse_due("   "))
        self.assertIsNone(parse_due("none"))

    def test_rejects_malformed(self):
        for bad in ("04/03/2026", "next friday", "2026-3-4", "tomorrow-ish"):
            with self.assertRaises(ValidationError):
                parse_due(bad)

    def test_rejects_impossible_date(self):
        with self.assertRaises(ValidationError):
            parse_due("2026-02-30")
        with self.assertRaises(ValidationError):
            parse_due("2026-13-01")

    def test_rejects_impossible_time(self):
        with self.assertRaises(ValidationError):
            parse_due("2026-03-04T25:00")


class TestDueDates(unittest.TestCase):
    def setUp(self):
        self.store = TaskStore(":memory:")

    def tearDown(self):
        self.store.close()

    def test_add_defaults_to_no_due_date(self):
        task = self.store.add("no due date")
        self.assertIsNone(task.due_at)
        self.assertIsNone(task.due_date)
        self.assertFalse(task.is_overdue)
        self.assertFalse(task.is_due_today)

    def test_add_stores_due_date(self):
        task = self.store.add("due soon", due_at="2026-03-04")
        self.assertEqual(task.due_at, "2026-03-04")
        self.assertEqual(task.due_date, "2026-03-04")

    def test_add_rejects_bad_due_date(self):
        with self.assertRaises(ValidationError):
            self.store.add("bad", due_at="sometime")

    def test_update_sets_and_clears_due_date(self):
        task = self.store.add("task")
        updated = self.store.update(task.id, due_at="2026-03-04")
        self.assertEqual(updated.due_at, "2026-03-04")

        cleared = self.store.update(task.id, due_at=None)
        self.assertIsNone(cleared.due_at)

    def test_update_omitting_due_leaves_it_alone(self):
        task = self.store.add("task", due_at="2026-03-04")
        updated = self.store.update(task.id, title="renamed")
        self.assertEqual(updated.due_at, "2026-03-04")

    def test_due_today_flag(self):
        task = self.store.add("today", due_at=utc_today())
        self.assertTrue(task.is_due_today)
        self.assertFalse(task.is_overdue)

    def test_overdue_flag_for_past_date(self):
        past = (datetime.now(timezone.utc).date() - timedelta(days=3)).isoformat()
        task = self.store.add("late", due_at=past)
        self.assertTrue(task.is_overdue)
        self.assertFalse(task.is_due_today)

    def test_future_date_is_neither_overdue_nor_today(self):
        future = (datetime.now(timezone.utc).date() + timedelta(days=3)).isoformat()
        task = self.store.add("later", due_at=future)
        self.assertFalse(task.is_overdue)
        self.assertFalse(task.is_due_today)

    def test_completed_task_is_never_overdue(self):
        past = (datetime.now(timezone.utc).date() - timedelta(days=3)).isoformat()
        task = self.store.add("late", due_at=past)
        done = self.store.complete(task.id)
        self.assertFalse(done.is_overdue)
        self.assertFalse(done.is_due_today)

    def test_list_orders_by_due_date_then_priority(self):
        late = self.store.add("late", due_at="2026-03-10")
        soon = self.store.add("soon", due_at="2026-03-01", priority="low")
        undated = self.store.add("undated", priority="high")
        self.assertEqual(
            [t.id for t in self.store.list()], [soon.id, late.id, undated.id]
        )

    def test_list_orders_a_bare_date_after_a_time_on_the_same_day(self):
        # A bare date means "due that day", so it should sort after a task
        # due earlier the same day.
        timed = self.store.add("timed", due_at="2026-03-01T09:00")
        bare = self.store.add("bare", due_at="2026-03-01")
        self.assertEqual([t.id for t in self.store.list()], [timed.id, bare.id])

    def test_list_filter_overdue(self):
        past = (datetime.now(timezone.utc).date() - timedelta(days=3)).isoformat()
        overdue = self.store.add("late", due_at=past)
        self.store.add("today", due_at=utc_today())
        self.store.add("none")
        self.assertEqual([t.id for t in self.store.list(due="overdue")], [overdue.id])

    def test_list_filter_today(self):
        today = self.store.add("today", due_at=utc_today())
        past = (datetime.now(timezone.utc).date() - timedelta(days=3)).isoformat()
        self.store.add("late", due_at=past)
        self.assertEqual([t.id for t in self.store.list(due="today")], [today.id])

    def test_list_filter_none(self):
        self.store.add("dated", due_at=utc_today())
        undated = self.store.add("undated")
        self.assertEqual([t.id for t in self.store.list(due="none")], [undated.id])

    def test_list_filter_any_includes_everything(self):
        self.store.add("dated", due_at=utc_today())
        self.store.add("undated")
        self.assertEqual(len(self.store.list(due="any")), 2)

    def test_list_filter_week(self):
        today = datetime.now(timezone.utc).date()
        soon = self.store.add("soon", due_at=(today + timedelta(days=2)).isoformat())
        later = self.store.add("later", due_at=(today + timedelta(days=30)).isoformat())
        found = [t.id for t in self.store.list(due="week")]
        self.assertIn(soon.id, found)
        self.assertNotIn(later.id, found)

    def test_due_filters_ignore_completed_tasks(self):
        past = (datetime.now(timezone.utc).date() - timedelta(days=3)).isoformat()
        task = self.store.add("late", due_at=past)
        self.store.complete(task.id)
        self.assertEqual(self.store.list(due="overdue"), [])
        self.assertEqual(self.store.list(due="today"), [])

    def test_counts_agree_with_the_due_filters(self):
        # Each due count must equal the number of tasks its filter returns.
        today = datetime.now(timezone.utc).date()
        self.store.add("overdue", due_at=(today - timedelta(days=2)).isoformat())
        self.store.add("today", due_at=today.isoformat())
        self.store.add("soon", due_at=(today + timedelta(days=3)).isoformat())
        self.store.add("much later", due_at=(today + timedelta(days=30)).isoformat())
        self.store.add("undated")

        counts = self.store.due_counts()
        for key in ("overdue", "today", "week", "none"):
            self.assertEqual(
                len(self.store.list(due=key)),
                counts[key],
                f"the {key} filter and its count disagree",
            )

    def test_due_count_none_means_no_due_date(self):
        # A task due far in the future has a due date, so it is not "none".
        today = datetime.now(timezone.utc).date()
        self.store.add("much later", due_at=(today + timedelta(days=30)).isoformat())
        self.store.add("undated")
        counts = self.store.due_counts()
        self.assertEqual(counts["none"], 1)
    def test_list_rejects_unknown_due_filter(self):
        with self.assertRaises(ValidationError):
            self.store.list(due="someday")

    def test_counts_include_due_breakdown(self):
        past = (datetime.now(timezone.utc).date() - timedelta(days=3)).isoformat()
        self.store.add("late", due_at=past)
        self.store.add("today", due_at=utc_today())
        self.store.add("undated")
        counts = self.store.counts()
        self.assertEqual(counts["by_due"]["overdue"], 1)
        self.assertEqual(counts["by_due"]["today"], 1)
        self.assertEqual(counts["by_due"]["none"], 1)

    def test_to_dict_exposes_due_fields(self):
        task = self.store.add("dated", due_at="2026-03-04")
        payload = task.to_dict()
        self.assertEqual(payload["due_at"], "2026-03-04")
        self.assertEqual(payload["due_date"], "2026-03-04")
        self.assertIn("is_overdue", payload)
        self.assertIn("is_due_today", payload)


class TestDueMigration(unittest.TestCase):
    def test_old_database_gains_due_at_column(self):
        """A database created before due_at existed must still open."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "tracker.db")

            conn = sqlite3.connect(path)
            conn.execute(
                "CREATE TABLE tasks ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " title TEXT NOT NULL,"
                " notes TEXT NOT NULL DEFAULT '',"
                " status TEXT NOT NULL DEFAULT 'open',"
                " priority INTEGER NOT NULL DEFAULT 2,"
                " created_at TEXT NOT NULL,"
                " updated_at TEXT NOT NULL,"
                " completed_at TEXT)"
            )
            conn.execute(
                "INSERT INTO tasks (title, notes, status, priority, created_at, updated_at)"
                " VALUES ('legacy', '', 'open', 2, '2026-01-01T00:00:00+00:00',"
                " '2026-01-01T00:00:00+00:00')"
            )
            conn.commit()
            conn.close()

            store = TaskStore(path)
            try:
                legacy = store.get(1)
                self.assertIsNotNone(legacy)
                self.assertEqual(legacy.title, "legacy")
                self.assertIsNone(legacy.due_at)

                # The migrated column must be writable.
                updated = store.update(legacy.id, due_at="2026-05-05")
                self.assertEqual(updated.due_at, "2026-05-05")
            finally:
                store.close()


class TestTaskStore(unittest.TestCase):
    def setUp(self):
        self.store = TaskStore(":memory:")

    def tearDown(self):
        self.store.close()

    def test_add_returns_task_with_defaults(self):
        task = self.store.add("write tests")
        self.assertEqual(task.title, "write tests")
        self.assertEqual(task.status, STATUS_OPEN)
        self.assertEqual(task.priority, PRIORITY_MEDIUM)
        self.assertEqual(task.notes, "")
        self.assertIsNone(task.completed_at)
        self.assertGreater(task.id, 0)

    def test_add_trims_and_collapses_whitespace(self):
        task = self.store.add("   ship   the   thing  ")
        self.assertEqual(task.title, "ship the thing")

    def test_add_rejects_empty_title(self):
        with self.assertRaises(ValidationError):
            self.store.add("   ")
        with self.assertRaises(ValidationError):
            self.store.add("")

    def test_add_rejects_overlong_title(self):
        with self.assertRaises(ValidationError):
            self.store.add("x" * 201)

    def test_add_rejects_bad_priority(self):
        with self.assertRaises(ValidationError):
            self.store.add("ok", priority="urgent")

    def test_get_returns_none_for_missing(self):
        self.assertIsNone(self.store.get(9999))

    def test_require_raises_for_missing(self):
        with self.assertRaises(ValidationError):
            self.store.require(9999)

    def test_complete_sets_status_and_timestamp(self):
        task = self.store.add("finish")
        done = self.store.complete(task.id)
        self.assertEqual(done.status, STATUS_DONE)
        self.assertTrue(done.is_done)
        self.assertIsNotNone(done.completed_at)

    def test_reopen_clears_timestamp(self):
        task = self.store.add("finish")
        self.store.complete(task.id)
        reopened = self.store.reopen(task.id)
        self.assertEqual(reopened.status, STATUS_OPEN)
        self.assertIsNone(reopened.completed_at)

    def test_complete_twice_keeps_original_timestamp(self):
        task = self.store.add("finish")
        first = self.store.complete(task.id)
        second = self.store.complete(task.id)
        self.assertEqual(first.completed_at, second.completed_at)

    def test_update_leaves_untouched_fields_alone(self):
        task = self.store.add("original", notes="keep me", priority="low")
        updated = self.store.update(task.id, title="changed")
        self.assertEqual(updated.title, "changed")
        self.assertEqual(updated.notes, "keep me")
        self.assertEqual(updated.priority, PRIORITY_LOW)

    def test_update_bumps_updated_at(self):
        task = self.store.add("x")
        updated = self.store.update(task.id, title="y")
        self.assertGreaterEqual(updated.updated_at, task.updated_at)

    def test_delete_removes_row(self):
        task = self.store.add("temporary")
        self.assertTrue(self.store.delete(task.id))
        self.assertIsNone(self.store.get(task.id))
        self.assertFalse(self.store.delete(task.id))

    def test_list_orders_by_priority_then_id(self):
        low = self.store.add("low one", priority="low")
        high = self.store.add("high one", priority="high")
        med = self.store.add("med one", priority="medium")
        self.assertEqual([t.id for t in self.store.list()], [high.id, med.id, low.id])

    def test_list_filters_by_status(self):
        open_task = self.store.add("open one")
        done_task = self.store.add("done one")
        self.store.complete(done_task.id)
        self.assertEqual([t.id for t in self.store.list(status="open")], [open_task.id])
        self.assertEqual([t.id for t in self.store.list(status="done")], [done_task.id])

    def test_list_filters_by_priority(self):
        high = self.store.add("h", priority="high")
        self.store.add("l", priority="low")
        self.assertEqual([t.id for t in self.store.list(priority="high")], [high.id])

    def test_list_search_matches_title_and_notes(self):
        titled = self.store.add("deploy the service")
        noted = self.store.add("something", notes="remember to deploy")
        self.store.add("unrelated")
        found = {t.id for t in self.store.list(search="deploy")}
        self.assertEqual(found, {titled.id, noted.id})

    def test_list_search_matches_each_word_independently(self):
        both = self.store.add("deploy the service")
        self.store.add("deploy the docs")
        self.store.add("unrelated")
        found = {t.id for t in self.store.list(search="deploy service")}
        self.assertEqual(found, {both.id})

    def test_list_search_words_may_match_across_title_and_notes(self):
        task = self.store.add("deploy it", notes="to production")
        found = {t.id for t in self.store.list(search="deploy production")}
        self.assertEqual(found, {task.id})

    def test_list_search_ignores_extra_whitespace(self):
        task = self.store.add("deploy the service")
        found = {t.id for t in self.store.list(search="  deploy   service  ")}
        self.assertEqual(found, {task.id})

    def test_list_search_requires_every_word(self):
        self.store.add("deploy the service")
        found = self.store.list(search="deploy unrelated")
        self.assertEqual(found, [])

    def test_counts(self):
        a = self.store.add("a")
        b = self.store.add("b", priority="high")
        self.store.add("c", priority="high")
        self.store.complete(b.id)
        counts = self.store.counts()
        self.assertEqual(counts["total"], 3)
        self.assertEqual(counts["open"], 2)
        self.assertEqual(counts["done"], 1)
        self.assertEqual(counts["by_priority"]["high"], 2)

    def test_counts_on_empty_store(self):
        counts = self.store.counts()
        self.assertEqual(counts["total"], 0)
        self.assertEqual(counts["open"], 0)

    def test_data_survives_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "nested", "tracker.db")
            store = TaskStore(path)
            task = store.add("persisted")
            store.close()

            reopened = TaskStore(path)
            try:
                found = reopened.get(task.id)
                self.assertIsNotNone(found)
                self.assertEqual(found.title, "persisted")
            finally:
                reopened.close()

    def test_to_dict_is_json_serialisable(self):
        import json

        task = self.store.add("serialisable", priority="high")
        payload = json.loads(json.dumps(task.to_dict()))
        self.assertEqual(payload["title"], "serialisable")
        self.assertEqual(payload["priority_name"], "high")
        self.assertEqual(payload["status"], STATUS_OPEN)


class TestBulkOperations(unittest.TestCase):
    """Tests for bulk update and bulk delete."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskStore(os.path.join(self.tmp.name, "tracker.db"))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def add(self, title="task"):
        return self.store.add(title)

    def test_bulk_update_sets_status_for_every_id(self):
        ids = [self.add().id for _ in range(3)]
        changed = self.store.bulk_update(ids, status=STATUS_DONE)
        self.assertEqual(len(changed), 3)
        for task in changed:
            self.assertEqual(task.status, STATUS_DONE)
            self.assertIsNotNone(task.completed_at)

    def test_bulk_update_skips_unknown_ids(self):
        task = self.add()
        changed = self.store.bulk_update([task.id, 9999], status=STATUS_DONE)
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0].id, task.id)

    def test_bulk_update_reopen_clears_completed_at(self):
        ids = [self.add().id for _ in range(2)]
        self.store.bulk_update(ids, status=STATUS_DONE)
        changed = self.store.bulk_update(ids, status=STATUS_OPEN)
        for task in changed:
            self.assertEqual(task.status, STATUS_OPEN)
            self.assertIsNone(task.completed_at)

    def test_bulk_update_does_not_restamp_completion_time(self):
        task = self.add()
        first = self.store.bulk_update([task.id], status=STATUS_DONE)[0]
        second = self.store.bulk_update([task.id], status=STATUS_DONE)[0]
        self.assertEqual(first.completed_at, second.completed_at)

    def test_bulk_update_sets_priority(self):
        ids = [self.add().id for _ in range(2)]
        changed = self.store.bulk_update(ids, priority=PRIORITY_LOW)
        for task in changed:
            self.assertEqual(task.priority, PRIORITY_LOW)

    def test_bulk_update_sets_and_clears_due_date(self):
        ids = [self.add().id for _ in range(2)]
        changed = self.store.bulk_update(ids, due_at="2026-05-05")
        for task in changed:
            self.assertEqual(task.due_at, "2026-05-05")

        cleared = self.store.bulk_update(ids, due_at=None)
        for task in cleared:
            self.assertIsNone(task.due_at)

    def test_bulk_update_with_no_fields_changes_nothing(self):
        task = self.add()
        before = task.updated_at
        changed = self.store.bulk_update([task.id])
        self.assertEqual(changed, [])
        self.assertEqual(self.store.get(task.id).updated_at, before)

    def test_bulk_update_with_empty_id_list(self):
        self.assertEqual(self.store.bulk_update([], status=STATUS_DONE), [])

    def test_bulk_update_rejects_unknown_status(self):
        task = self.add()
        with self.assertRaises(ValidationError):
            self.store.bulk_update([task.id], status="archived")

    def test_bulk_delete_removes_the_tasks(self):
        ids = [self.add().id for _ in range(3)]
        deleted = self.store.bulk_delete(ids)
        self.assertEqual(len(deleted), 3)
        self.assertEqual(self.store.list(), [])

    def test_bulk_delete_returns_only_what_existed(self):
        task = self.add()
        deleted = self.store.bulk_delete([task.id, 9999])
        self.assertEqual(len(deleted), 1)
        self.assertIsNone(self.store.get(task.id))

    def test_bulk_delete_with_empty_id_list(self):
        self.assertEqual(self.store.bulk_delete([]), [])

    def test_bulk_operations_collapse_duplicate_ids(self):
        task = self.add()
        changed = self.store.bulk_update([task.id, task.id, task.id], status=STATUS_DONE)
        self.assertEqual(len(changed), 1)
        deleted = self.store.bulk_delete([task.id, task.id])
        self.assertEqual(len(deleted), 1)


if __name__ == "__main__":
    unittest.main()
