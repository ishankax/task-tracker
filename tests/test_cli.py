"""Tests for the tracker command-line interface."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from tracker.cli import main


class CLITestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "tracker.db")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *argv):
        """Run the CLI with the temp database, returning (rc, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--db", self.db, *argv])
        return rc, out.getvalue(), err.getvalue()

    def test_add_prints_confirmation(self):
        rc, out, _ = self.run_cli("add", "write the docs")
        self.assertEqual(rc, 0)
        self.assertIn("write the docs", out)

    def test_add_json_output(self):
        rc, out, _ = self.run_cli("--json", "add", "json task", "--priority", "high")
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(payload["title"], "json task")
        self.assertEqual(payload["priority_name"], "high")

    def test_add_rejects_empty_title(self):
        rc, _, err = self.run_cli("add", "   ")
        self.assertEqual(rc, 2)
        self.assertIn("error:", err)

    def test_add_rejects_bad_priority(self):
        rc, _, err = self.run_cli("add", "task", "--priority", "urgent")
        self.assertEqual(rc, 2)
        self.assertIn("error:", err)

    def test_complete_and_reopen(self):
        _, out, _ = self.run_cli("--json", "add", "task one")
        task_id = json.loads(out)["id"]

        rc, out, _ = self.run_cli("--json", "complete", str(task_id))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["status"], "done")

        rc, out, _ = self.run_cli("--json", "reopen", str(task_id))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["status"], "open")

    def test_complete_missing_task_errors(self):
        rc, _, err = self.run_cli("complete", "9999")
        self.assertEqual(rc, 2)
        self.assertIn("no task with id", err)

    def test_delete_removes_task(self):
        _, out, _ = self.run_cli("--json", "add", "temp")
        task_id = json.loads(out)["id"]
        rc, out, _ = self.run_cli("--json", "delete", str(task_id))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["deleted"], task_id)
        rc, out, _ = self.run_cli("list")
        self.assertIn("no tasks", out)

    def test_list_shows_tasks(self):
        self.run_cli("add", "visible task")
        rc, out, _ = self.run_cli("list")
        self.assertEqual(rc, 0)
        self.assertIn("visible task", out)
        self.assertIn("1 task(s)", out)

    def test_list_shows_notes_regardless_of_filter(self):
        """Filtering by status must not change how much detail each task shows."""
        self.run_cli("add", "has notes", "--notes", "important detail")
        _, out, _ = self.run_cli("list")
        self.assertIn("important detail", out)
        _, filtered, _ = self.run_cli("list", "--status", "open")
        self.assertIn("important detail", filtered)

    def test_list_filter_by_status(self):
        _, out, _ = self.run_cli("--json", "add", "still open")
        other = json.loads(out)["id"]
        self.run_cli("add", "now done")
        self.run_cli("complete", str(other))
        rc, out, _ = self.run_cli("--json", "list", "--status", "open")
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(out)), 1)

    def test_list_filter_by_search(self):
        self.run_cli("add", "find the needle")
        self.run_cli("add", "haystack")
        rc, out, _ = self.run_cli("--json", "list", "--search", "needle")
        self.assertEqual(rc, 0)
        found = json.loads(out)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["title"], "find the needle")

    def test_edit_updates_fields(self):
        _, out, _ = self.run_cli("--json", "add", "before")
        task_id = json.loads(out)["id"]
        rc, out, _ = self.run_cli("--json", "edit", str(task_id), "--title", "after")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["title"], "after")

    def test_stats(self):
        _, out, _ = self.run_cli("--json", "add", "a")
        task_id = json.loads(out)["id"]
        self.run_cli("add", "b")
        self.run_cli("complete", str(task_id))
        rc, out, _ = self.run_cli("--json", "stats")
        self.assertEqual(rc, 0)
        counts = json.loads(out)
        self.assertEqual(counts["total"], 2)
        self.assertEqual(counts["open"], 1)
        self.assertEqual(counts["done"], 1)


class CLIDueDateTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "tracker.db")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--db", self.db, *argv])
        return rc, out.getvalue(), err.getvalue()

    def test_add_with_due_date(self):
        rc, out, _ = self.run_cli(
            "--json", "add", "ship it", "--due", "2026-03-04"
        )
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(payload["due_at"], "2026-03-04")
        self.assertEqual(payload["due_date"], "2026-03-04")

    def test_add_with_due_today_keyword(self):
        rc, out, _ = self.run_cli("--json", "add", "today task", "--due", "today")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["is_due_today"], True)

    def test_add_rejects_bad_due_date(self):
        rc, _, err = self.run_cli("add", "task", "--due", "someday")
        self.assertEqual(rc, 2)
        self.assertIn("error:", err)

    def test_edit_sets_due_date(self):
        _, out, _ = self.run_cli("--json", "add", "task")
        task_id = json.loads(out)["id"]
        rc, out, _ = self.run_cli(
            "--json", "edit", str(task_id), "--due", "2026-03-04"
        )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["due_at"], "2026-03-04")

    def test_edit_clear_due_removes_it(self):
        _, out, _ = self.run_cli(
            "--json", "add", "task", "--due", "2026-03-04"
        )
        task_id = json.loads(out)["id"]
        rc, out, _ = self.run_cli("--json", "edit", str(task_id), "--clear-due")
        self.assertEqual(rc, 0)
        self.assertIsNone(json.loads(out)["due_at"])

    def test_edit_without_due_flag_leaves_it_alone(self):
        _, out, _ = self.run_cli(
            "--json", "add", "task", "--due", "2026-03-04"
        )
        task_id = json.loads(out)["id"]
        rc, out, _ = self.run_cli("--json", "edit", str(task_id), "--title", "renamed")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["due_at"], "2026-03-04")

    def test_list_shows_due_date(self):
        self.run_cli("add", "dated task", "--due", "2026-03-04")
        rc, out, _ = self.run_cli("list")
        self.assertEqual(rc, 0)
        self.assertIn("due 2026-03-04", out)

    def test_list_filter_by_due(self):
        self.run_cli("add", "late task", "--due", "2020-01-01")
        self.run_cli("add", "undated task")
        rc, out, _ = self.run_cli("--json", "list", "--due", "overdue")
        self.assertEqual(rc, 0)
        found = json.loads(out)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["title"], "late task")

    def test_list_filter_by_due_none(self):
        self.run_cli("add", "dated task", "--due", "2026-03-04")
        self.run_cli("add", "undated task")
        rc, out, _ = self.run_cli("--json", "list", "--due", "none")
        self.assertEqual(rc, 0)
        found = json.loads(out)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["title"], "undated task")

    def test_list_rejects_unknown_due_filter(self):
        rc, _, err = self.run_cli("list", "--due", "someday")
        self.assertNotEqual(rc, 0)
        self.assertTrue(err)

    def test_stats_include_due_breakdown(self):
        self.run_cli("add", "late task", "--due", "2020-01-01")
        self.run_cli("add", "undated task")
        rc, out, _ = self.run_cli("--json", "stats")
        self.assertEqual(rc, 0)
        counts = json.loads(out)
        self.assertEqual(counts["by_due"]["overdue"], 1)
        self.assertEqual(counts["by_due"]["none"], 1)

    def test_overdue_is_marked_in_list_output(self):
        self.run_cli("add", "late task", "--due", "2020-01-01")
        rc, out, _ = self.run_cli("list")
        self.assertEqual(rc, 0)
        self.assertIn("OVERDUE", out)


class BulkCLITestCase(CLITestCase):
    """Tests for the bulk commands."""

    def add_three(self):
        ids = []
        for name in ("one", "two", "three"):
            _, out, _ = self.run_cli("--json", "add", name)
            ids.append(json.loads(out)["id"])
        return ids

    def test_bulk_complete_marks_every_id_done(self):
        ids = self.add_three()
        rc, out, _ = self.run_cli("--json", "bulk-complete", *[str(i) for i in ids])
        self.assertEqual(rc, 0)
        changed = json.loads(out)["changed"]
        self.assertEqual(len(changed), 3)
        for task in changed:
            self.assertEqual(task["status"], "done")
            self.assertIsNotNone(task["completed_at"])

    def test_bulk_complete_skips_unknown_ids(self):
        ids = self.add_three()
        rc, out, _ = self.run_cli(
            "--json", "bulk-complete", str(ids[0]), "9999"
        )
        self.assertEqual(rc, 0)
        changed = json.loads(out)["changed"]
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0]["id"], ids[0])

    def test_bulk_reopen_clears_completion_time(self):
        ids = self.add_three()
        self.run_cli("bulk-complete", *[str(i) for i in ids])
        rc, out, _ = self.run_cli("--json", "bulk-reopen", *[str(i) for i in ids])
        self.assertEqual(rc, 0)
        for task in json.loads(out)["changed"]:
            self.assertEqual(task["status"], "open")
            self.assertIsNone(task["completed_at"])

    def test_bulk_priority_changes_priority(self):
        ids = self.add_three()
        rc, out, _ = self.run_cli(
            "--json", "bulk-priority", *[str(i) for i in ids], "--priority", "low"
        )
        self.assertEqual(rc, 0)
        for task in json.loads(out)["changed"]:
            self.assertEqual(task["priority_name"], "low")

    def test_bulk_priority_rejects_unknown_priority(self):
        ids = self.add_three()
        rc, _, err = self.run_cli(
            "bulk-priority", str(ids[0]), "--priority", "urgent"
        )
        self.assertNotEqual(rc, 0)
        self.assertTrue(err)

    def test_bulk_delete_removes_tasks(self):
        ids = self.add_three()
        rc, out, _ = self.run_cli("--json", "bulk-delete", *[str(i) for i in ids])
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(out)["changed"]), 3)

        rc, out, _ = self.run_cli("--json", "list")
        self.assertEqual(len(json.loads(out)), 0)

    def test_bulk_duplicate_ids_are_collapsed(self):
        ids = self.add_three()
        rc, out, _ = self.run_cli(
            "--json", "bulk-complete", str(ids[0]), str(ids[0]), str(ids[0])
        )
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(out)["changed"]), 1)


class ExportCLITestCase(CLITestCase):
    """Tests for the export command."""

    def test_export_markdown_has_a_table(self):
        self.run_cli("add", "write docs", "--priority", "high")
        rc, out, _ = self.run_cli("export")
        self.assertEqual(rc, 0)
        self.assertIn("# Tasks", out)
        self.assertIn("| ID | Task | Priority | Due | Notes |", out)
        self.assertIn("write docs", out)

    def test_export_markdown_escapes_pipes(self):
        self.run_cli("add", "pipe | inside title")
        rc, out, _ = self.run_cli("export")
        self.assertEqual(rc, 0)
        self.assertIn(r"pipe \| inside title", out)
        # The unescaped pipe must not appear inside a cell.
        self.assertNotIn("pipe | inside title", out)

    def test_export_markdown_flattens_newlines_in_notes(self):
        self.run_cli("add", "multi", "--notes", "one\ntwo")
        rc, out, _ = self.run_cli("export")
        self.assertEqual(rc, 0)
        self.assertIn("one two", out)

    def test_export_json_is_parseable(self):
        self.run_cli("add", "json export")
        rc, out, _ = self.run_cli("export", "--format", "json")
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(len(payload), 1)
        self.assertEqual(payload[0]["title"], "json export")

    def test_export_honours_filters(self):
        self.run_cli("add", "open one")
        _, out, _ = self.run_cli("--json", "add", "done one")
        done_id = json.loads(out)["id"]
        self.run_cli("complete", str(done_id))

        rc, out, _ = self.run_cli("export", "--format", "json", "--status", "open")
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(len(payload), 1)
        self.assertEqual(payload[0]["title"], "open one")

    def test_export_to_file(self):
        self.run_cli("add", "file task")
        target = os.path.join(self.tmp.name, "out.md")
        rc, out, _ = self.run_cli("export", "--output", target)
        self.assertEqual(rc, 0)
        self.assertIn("exported 1 task(s)", out)
        with open(target, encoding="utf-8") as handle:
            self.assertIn("file task", handle.read())

    def test_export_marks_overdue_tasks(self):
        self.run_cli("add", "late", "--due", "2020-01-01")
        rc, out, _ = self.run_cli("export")
        self.assertEqual(rc, 0)
        self.assertIn("(overdue)", out)


class TrashCLITestCase(CLITestCase):
    """Tests for the trash, restore and purge commands."""

    def add_task(self, title="temp"):
        _, out, _ = self.run_cli("--json", "add", title)
        return json.loads(out)["id"]

    def test_delete_hides_the_task_from_the_list(self):
        task_id = self.add_task()
        rc, out, _ = self.run_cli("--json", "delete", str(task_id))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["deleted"], task_id)

        rc, out, _ = self.run_cli("--json", "list")
        self.assertEqual(json.loads(out), [])

    def test_restore_brings_the_task_back(self):
        task_id = self.add_task("resurrect me")
        self.run_cli("delete", str(task_id))
        rc, out, _ = self.run_cli("--json", "restore", str(task_id))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["title"], "resurrect me")

        rc, out, _ = self.run_cli("--json", "list")
        self.assertEqual(len(json.loads(out)), 1)

    def test_restore_of_a_live_task_errors(self):
        task_id = self.add_task("alive")
        rc, _, err = self.run_cli("restore", str(task_id))
        self.assertEqual(rc, 2)
        self.assertIn("error:", err)

    def test_trash_lists_deleted_tasks(self):
        task_id = self.add_task("gone soon")
        self.run_cli("delete", str(task_id))
        rc, out, _ = self.run_cli("trash")
        self.assertEqual(rc, 0)
        self.assertIn("gone soon", out)
        self.assertIn("1 task(s) in the trash", out)

    def test_trash_is_empty_when_nothing_was_deleted(self):
        self.add_task("alive")
        rc, out, _ = self.run_cli("trash")
        self.assertEqual(rc, 0)
        self.assertIn("trash is empty", out)

    def test_trash_ids_flag_lists_only_the_ids(self):
        task_id = self.add_task("gone soon")
        self.run_cli("delete", str(task_id))
        rc, out, _ = self.run_cli("trash", "--ids")
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), str(task_id))

    def test_purge_removes_the_task_for_good(self):
        task_id = self.add_task("gone forever")
        self.run_cli("delete", str(task_id))
        rc, out, _ = self.run_cli("--json", "purge", str(task_id))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["purged"], task_id)

        rc, out, _ = self.run_cli("trash")
        self.assertIn("trash is empty", out)

    def test_purge_of_an_unknown_task_errors(self):
        rc, _, err = self.run_cli("purge", "9999")
        self.assertEqual(rc, 2)
        self.assertIn("error:", err)

    def test_empty_trash_removes_every_deleted_task(self):
        ids = [self.add_task(f"task {i}") for i in range(3)]
        for task_id in ids:
            self.run_cli("delete", str(task_id))
        rc, out, _ = self.run_cli("--json", "empty-trash")
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(out)["purged"]), 3)

        rc, out, _ = self.run_cli("trash")
        self.assertIn("trash is empty", out)

    def test_bulk_restore_brings_tasks_back(self):
        ids = [self.add_task(f"task {i}") for i in range(3)]
        self.run_cli("bulk-delete", *[str(i) for i in ids])
        rc, out, _ = self.run_cli(
            "--json", "bulk-restore", *[str(i) for i in ids]
        )
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(out)["changed"]), 3)

        rc, out, _ = self.run_cli("--json", "list")
        self.assertEqual(len(json.loads(out)), 3)

    def test_stats_report_the_trash_count(self):
        task_id = self.add_task()
        self.run_cli("delete", str(task_id))
        rc, out, _ = self.run_cli("--json", "stats")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["trashed"], 1)

    def test_stats_text_output_shows_the_trash_count(self):
        task_id = self.add_task()
        self.run_cli("delete", str(task_id))
        rc, out, _ = self.run_cli("stats")
        self.assertEqual(rc, 0)
        self.assertIn("trash: 1", out)


if __name__ == "__main__":
    unittest.main()
