"""Tests for undoable deletes: the trash, restore and purge."""

import os
import sqlite3
import tempfile
import unittest

from tracker.models import STATUS_OPEN, ValidationError
from tracker.storage import TaskStore


class TestTrash(unittest.TestCase):
    """Deleting a task moves it to the trash instead of removing it."""

    def setUp(self):
        self.store = TaskStore(":memory:")

    def tearDown(self):
        self.store.close()

    def test_delete_hides_the_task_but_keeps_the_row(self):
        task = self.store.add("temporary")
        self.assertTrue(self.store.delete(task.id))
        self.assertIsNone(self.store.get(task.id))
        # The row is still there, so the delete can be undone.
        self.assertIsNotNone(self.store.get(task.id, include_deleted=True))

    def test_deleted_task_is_not_listed(self):
        task = self.store.add("temporary")
        self.store.delete(task.id)
        self.assertEqual(self.store.list(), [])

    def test_deleted_task_leaves_the_counts(self):
        task = self.store.add("temporary")
        self.store.delete(task.id)
        counts = self.store.counts()
        self.assertEqual(counts["total"], 0)
        self.assertEqual(counts["open"], 0)
        self.assertEqual(counts["trashed"], 1)

    def test_delete_twice_reports_nothing_was_deleted(self):
        task = self.store.add("temporary")
        self.assertTrue(self.store.delete(task.id))
        self.assertFalse(self.store.delete(task.id))

    def test_restore_brings_the_task_back(self):
        task = self.store.add("temporary", notes="keep me")
        self.store.delete(task.id)
        restored = self.store.restore(task.id)
        self.assertEqual(restored.title, "temporary")
        self.assertEqual(restored.notes, "keep me")
        self.assertIsNone(restored.deleted_at)
        self.assertEqual([t.id for t in self.store.list()], [task.id])

    def test_restore_preserves_the_other_fields(self):
        task = self.store.add("temporary", notes="note", priority="high")
        self.store.delete(task.id)
        restored = self.store.restore(task.id)
        self.assertEqual(restored.priority_name, "high")
        self.assertEqual(restored.notes, "note")
        self.assertEqual(restored.status, STATUS_OPEN)

    def test_restore_of_a_live_task_is_an_error(self):
        task = self.store.add("alive")
        with self.assertRaises(ValidationError):
            self.store.restore(task.id)

    def test_restore_of_an_unknown_task_is_an_error(self):
        with self.assertRaises(ValidationError):
            self.store.restore(9999)

    def test_trash_lists_deleted_tasks_newest_first(self):
        first = self.store.add("first")
        second = self.store.add("second")
        self.store.delete(first.id)
        self.store.delete(second.id)
        found = [t.id for t in self.store.trash()]
        self.assertEqual(found, [second.id, first.id])

    def test_trash_is_empty_when_nothing_was_deleted(self):
        self.store.add("alive")
        self.assertEqual(self.store.trash(), [])

    def test_purge_removes_the_row_for_good(self):
        task = self.store.add("temporary")
        self.store.delete(task.id)
        self.assertTrue(self.store.purge(task.id))
        self.assertIsNone(self.store.get(task.id, include_deleted=True))
        self.assertEqual(self.store.trash(), [])

    def test_purge_of_an_unknown_task_reports_nothing_removed(self):
        self.assertFalse(self.store.purge(9999))

    def test_empty_trash_removes_every_deleted_task(self):
        ids = [self.store.add(f"task {i}").id for i in range(3)]
        keep = self.store.add("keep me")
        for task_id in ids:
            self.store.delete(task_id)

        removed = self.store.empty_trash()
        self.assertEqual(len(removed), 3)
        self.assertEqual(self.store.trash(), [])
        # The task that was never deleted is untouched.
        self.assertIsNotNone(self.store.get(keep.id))

    def test_deleting_a_task_twice_does_not_duplicate_it_in_the_trash(self):
        task = self.store.add("temporary")
        self.store.delete(task.id)
        self.store.delete(task.id)
        self.assertEqual(len(self.store.trash()), 1)

    def test_to_dict_exposes_the_deleted_fields(self):
        task = self.store.add("temporary")
        self.store.delete(task.id)
        payload = self.store.get(task.id, include_deleted=True).to_dict()
        self.assertTrue(payload["is_deleted"])
        self.assertIsNotNone(payload["deleted_at"])

    def test_a_live_task_is_not_marked_deleted(self):
        task = self.store.add("alive")
        self.assertFalse(task.is_deleted)
        self.assertFalse(task.to_dict()["is_deleted"])

    def test_deleted_task_is_not_overdue_or_due_today(self):
        from tracker.models import utc_today

        task = self.store.add("late", due_at=utc_today())
        self.store.delete(task.id)
        deleted = self.store.get(task.id, include_deleted=True)
        self.assertFalse(deleted.is_due_today)
        self.assertFalse(deleted.is_overdue)


class TestBulkTrash(unittest.TestCase):
    """Bulk delete and bulk restore."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TaskStore(os.path.join(self.tmp.name, "tracker.db"))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_bulk_delete_moves_the_tasks_to_the_trash(self):
        ids = [self.store.add(f"task {i}").id for i in range(3)]
        deleted = self.store.bulk_delete(ids)
        self.assertEqual(len(deleted), 3)
        self.assertEqual(self.store.list(), [])
        self.assertEqual(len(self.store.trash()), 3)

    def test_bulk_delete_skips_tasks_already_deleted(self):
        task = self.store.add("task")
        self.store.delete(task.id)
        deleted = self.store.bulk_delete([task.id])
        self.assertEqual(deleted, [])
        self.assertEqual(len(self.store.trash()), 1)

    def test_bulk_restore_brings_tasks_back(self):
        ids = [self.store.add(f"task {i}").id for i in range(3)]
        self.store.bulk_delete(ids)
        restored = self.store.bulk_restore(ids)
        self.assertEqual(len(restored), 3)
        self.assertEqual(self.store.trash(), [])
        self.assertEqual(len(self.store.list()), 3)

    def test_bulk_restore_skips_tasks_that_are_not_deleted(self):
        live = self.store.add("live")
        gone = self.store.add("gone")
        self.store.delete(gone.id)
        restored = self.store.bulk_restore([live.id, gone.id])
        self.assertEqual([t.id for t in restored], [gone.id])

    def test_bulk_purge_removes_tasks_for_good(self):
        ids = [self.store.add(f"task {i}").id for i in range(3)]
        self.store.bulk_delete(ids)
        purged = self.store.bulk_purge(ids)
        self.assertEqual(len(purged), 3)
        self.assertEqual(self.store.trash(), [])
        for task_id in ids:
            self.assertIsNone(self.store.get(task_id, include_deleted=True))

    def test_bulk_operations_on_a_live_task_do_not_touch_it(self):
        live = self.store.add("live")
        self.store.bulk_update([live.id], priority="low")
        self.assertEqual(self.store.get(live.id).priority_name, "low")

    def test_bulk_update_skips_deleted_tasks(self):
        task = self.store.add("task")
        self.store.delete(task.id)
        changed = self.store.bulk_update([task.id], priority="low")
        self.assertEqual(changed, [])
        self.assertEqual(
            self.store.get(task.id, include_deleted=True).priority_name, "medium"
        )


class TestTrashMigration(unittest.TestCase):
    """A database created before the trash existed must still open."""

    def test_old_database_gains_deleted_at_column(self):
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
                " completed_at TEXT,"
                " due_at TEXT)"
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
                self.assertIsNone(legacy.deleted_at)
                self.assertFalse(legacy.is_deleted)

                # The migrated column must be usable.
                store.delete(legacy.id)
                self.assertEqual(len(store.trash()), 1)
                restored = store.restore(legacy.id)
                self.assertEqual(restored.title, "legacy")
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
