"""Tests for the tracker's JSON API, exercised over a real HTTP server."""

import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from tracker.storage import TaskStore
from tracker.web import TrackerHandler


class WebAPITestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = TaskStore(":memory:")
        handler = type("BoundHandler", (TrackerHandler,), {"store": cls.store})
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.store.close()

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def request(self, method, path, payload=None):
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.url(path), data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                body = resp.read().decode()
                return resp.status, json.loads(body) if body else None
        except urllib.error.HTTPError as exc:
            body = exc.read().decode()
            return exc.code, json.loads(body) if body else None

    def setUp(self):
        for task in self.store.list():
            self.store.delete(task.id)
        # Delete is now reversible, so the trash has to be emptied too or it
        # would leak tasks from one test into the next.
        self.store.empty_trash()

    def test_index_serves_html(self):
        with urllib.request.urlopen(self.url("/"), timeout=5) as resp:
            body = resp.read().decode()
            self.assertEqual(resp.status, 200)
            self.assertIn("<title>Task Tracker</title>", body)

    def test_create_and_list(self):
        status, task = self.request("POST", "/api/tasks", {"title": "via api", "priority": "high"})
        self.assertEqual(status, 201)
        self.assertEqual(task["title"], "via api")
        self.assertEqual(task["priority_name"], "high")

        status, tasks = self.request("GET", "/api/tasks")
        self.assertEqual(status, 200)
        self.assertEqual(len(tasks), 1)

    def test_create_rejects_empty_title(self):
        status, payload = self.request("POST", "/api/tasks", {"title": "  "})
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_create_rejects_invalid_json(self):
        req = urllib.request.Request(
            self.url("/api/tasks"),
            data=b"{not json",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=5)
            self.fail("expected HTTPError")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)

    def test_oversized_body_is_rejected(self):
        """A huge Content-Length must not be read into memory."""
        req = urllib.request.Request(
            self.url("/api/tasks"),
            data=b"x" * (64 * 1024 + 1),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=5)
            self.fail("expected HTTPError")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)
            self.assertIn("too large", exc.read().decode().lower())

    def test_get_single_task(self):
        _, created = self.request("POST", "/api/tasks", {"title": "fetch me"})
        status, task = self.request("GET", f"/api/tasks/{created['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(task["title"], "fetch me")

    def test_get_missing_task_404(self):
        status, payload = self.request("GET", "/api/tasks/9999")
        self.assertEqual(status, 404)
        self.assertIn("error", payload)

    def test_patch_status_to_done(self):
        _, created = self.request("POST", "/api/tasks", {"title": "patch me"})
        status, task = self.request("PATCH", f"/api/tasks/{created['id']}", {"status": "done"})
        self.assertEqual(status, 200)
        self.assertEqual(task["status"], "done")
        self.assertIsNotNone(task["completed_at"])

    def test_patch_rejects_bad_status(self):
        _, created = self.request("POST", "/api/tasks", {"title": "patch me"})
        status, payload = self.request("PATCH", f"/api/tasks/{created['id']}", {"status": "banana"})
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_patch_updates_multiple_fields_at_once(self):
        """The web UI's edit dialog PATCHes title, notes, and priority together."""
        _, created = self.request(
            "POST", "/api/tasks", {"title": "before", "notes": "old", "priority": "low"}
        )
        status, task = self.request(
            "PATCH",
            f"/api/tasks/{created['id']}",
            {"title": "after", "notes": "new", "priority": "high"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(task["title"], "after")
        self.assertEqual(task["notes"], "new")
        self.assertEqual(task["priority_name"], "high")

    def test_patch_leaves_omitted_fields_alone(self):
        _, created = self.request(
            "POST", "/api/tasks", {"title": "keep notes", "notes": "untouched", "priority": "high"}
        )
        status, task = self.request("PATCH", f"/api/tasks/{created['id']}", {"title": "new title"})
        self.assertEqual(status, 200)
        self.assertEqual(task["title"], "new title")
        self.assertEqual(task["notes"], "untouched")
        self.assertEqual(task["priority_name"], "high")

    def test_patch_missing_task_404(self):
        status, payload = self.request("PATCH", "/api/tasks/9999", {"title": "x"})
        self.assertEqual(status, 404)
        self.assertIn("error", payload)

    def test_non_numeric_task_id_is_a_bad_request(self):
        status, payload = self.request("PATCH", "/api/tasks/abc", {"title": "x"})
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_page_contains_edit_dialog(self):
        """The UI must expose an edit control for every task."""
        with urllib.request.urlopen(self.url("/"), timeout=5) as resp:
            body = resp.read().decode()
        self.assertIn('id="editModal"', body)
        self.assertIn('data-act="edit"', body)
        self.assertIn("function openEdit", body)

    def test_delete_task(self):
        _, created = self.request("POST", "/api/tasks", {"title": "delete me"})
        status, payload = self.request("DELETE", f"/api/tasks/{created['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(payload["deleted"], created["id"])

    def test_delete_missing_task_404(self):
        status, _ = self.request("DELETE", "/api/tasks/9999")
        self.assertEqual(status, 404)

    def test_filters(self):
        _, a = self.request("POST", "/api/tasks", {"title": "alpha", "priority": "high"})
        self.request("POST", "/api/tasks", {"title": "beta", "priority": "low"})
        self.request("PATCH", f"/api/tasks/{a['id']}", {"status": "done"})

        status, tasks = self.request("GET", "/api/tasks?status=open")
        self.assertEqual(status, 200)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["title"], "beta")

        status, tasks = self.request("GET", "/api/tasks?priority=high")
        self.assertEqual(len(tasks), 1)

        status, tasks = self.request("GET", "/api/tasks?search=bet")
        self.assertEqual(len(tasks), 1)

    def test_stats_endpoint(self):
        _, a = self.request("POST", "/api/tasks", {"title": "stat me"})
        self.request("POST", "/api/tasks", {"title": "another"})
        self.request("PATCH", f"/api/tasks/{a['id']}", {"status": "done"})

        status, counts = self.request("GET", "/api/stats")
        self.assertEqual(status, 200)
        self.assertEqual(counts["total"], 2)
        self.assertEqual(counts["open"], 1)
        self.assertEqual(counts["done"], 1)

    def test_unknown_route_404(self):
        status, _ = self.request("GET", "/api/nope")
        self.assertEqual(status, 404)


class TestDueDatesOverHTTP(WebAPITestCase):
    def test_create_with_due_date(self):
        status, task = self.request(
            "POST", "/api/tasks", {"title": "due later", "due_at": "2026-03-04"}
        )
        self.assertEqual(status, 201)
        self.assertEqual(task["due_at"], "2026-03-04")
        self.assertEqual(task["due_date"], "2026-03-04")

    def test_create_without_due_date(self):
        status, task = self.request("POST", "/api/tasks", {"title": "no due"})
        self.assertEqual(status, 201)
        self.assertIsNone(task["due_at"])

    def test_create_rejects_bad_due_date(self):
        status, payload = self.request(
            "POST", "/api/tasks", {"title": "bad due", "due_at": "someday"}
        )
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_patch_sets_due_date(self):
        _, created = self.request("POST", "/api/tasks", {"title": "patch due"})
        status, task = self.request(
            "PATCH", f"/api/tasks/{created['id']}", {"due_at": "2026-03-04"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(task["due_at"], "2026-03-04")

    def test_patch_null_clears_due_date(self):
        _, created = self.request(
            "POST", "/api/tasks", {"title": "clear due", "due_at": "2026-03-04"}
        )
        status, task = self.request(
            "PATCH", f"/api/tasks/{created['id']}", {"due_at": None}
        )
        self.assertEqual(status, 200)
        self.assertIsNone(task["due_at"])

    def test_patch_omitting_due_leaves_it_alone(self):
        _, created = self.request(
            "POST", "/api/tasks", {"title": "keep due", "due_at": "2026-03-04"}
        )
        status, task = self.request(
            "PATCH", f"/api/tasks/{created['id']}", {"title": "renamed"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(task["due_at"], "2026-03-04")

    def test_patch_rejects_bad_due_date(self):
        _, created = self.request("POST", "/api/tasks", {"title": "bad due"})
        status, _ = self.request(
            "PATCH", f"/api/tasks/{created['id']}", {"due_at": "not-a-date"}
        )
        self.assertEqual(status, 400)

    def test_due_filter(self):
        _, overdue = self.request(
            "POST", "/api/tasks", {"title": "late", "due_at": "2020-01-01"}
        )
        self.request("POST", "/api/tasks", {"title": "undated"})

        status, tasks = self.request("GET", "/api/tasks?due=overdue")
        self.assertEqual(status, 200)
        self.assertEqual([t["id"] for t in tasks], [overdue["id"]])

        status, tasks = self.request("GET", "/api/tasks?due=none")
        self.assertEqual(status, 200)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["title"], "undated")

    def test_due_filter_rejects_unknown_value(self):
        status, payload = self.request("GET", "/api/tasks?due=someday")
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_status_filter_rejects_unknown_value(self):
        status, payload = self.request("GET", "/api/tasks?status=archived")
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_stats_include_due_counts(self):
        self.request("POST", "/api/tasks", {"title": "late", "due_at": "2020-01-01"})
        self.request("POST", "/api/tasks", {"title": "undated"})
        status, counts = self.request("GET", "/api/stats")
        self.assertEqual(status, 200)
        self.assertEqual(counts["by_due"]["overdue"], 1)
        self.assertEqual(counts["by_due"]["none"], 1)

    def test_page_exposes_due_controls(self):
        with urllib.request.urlopen(self.url("/"), timeout=5) as resp:
            body = resp.read().decode()
        self.assertIn('id="due"', body)
        self.assertIn('id="filterDue"', body)
        self.assertIn('id="eDue"', body)
        self.assertIn("function dueBadge", body)


class BulkAPITestCase(WebAPITestCase):
    """Tests for the bulk endpoint."""

    def make_tasks(self, count=3):
        ids = []
        for index in range(count):
            status, task = self.request(
                "POST", "/api/tasks", {"title": f"task {index}", "priority": "high"}
            )
            self.assertEqual(status, 201)
            ids.append(task["id"])
        return ids

    def test_bulk_complete_marks_tasks_done(self):
        ids = self.make_tasks()
        status, payload = self.request(
            "POST", "/api/tasks/bulk", {"ids": ids, "action": "complete"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["changed"]), 3)
        for task in payload["changed"]:
            self.assertEqual(task["status"], "done")
            self.assertIsNotNone(task["completed_at"])

    def test_bulk_skips_unknown_ids(self):
        ids = self.make_tasks(1)
        status, payload = self.request(
            "POST", "/api/tasks/bulk", {"ids": [ids[0], 9999], "action": "complete"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["changed"]), 1)
        self.assertEqual(payload["changed"][0]["id"], ids[0])

    def test_bulk_reopen_clears_completion(self):
        ids = self.make_tasks()
        self.request("POST", "/api/tasks/bulk", {"ids": ids, "action": "complete"})
        status, payload = self.request(
            "POST", "/api/tasks/bulk", {"ids": ids, "action": "reopen"}
        )
        self.assertEqual(status, 200)
        for task in payload["changed"]:
            self.assertEqual(task["status"], "open")
            self.assertIsNone(task["completed_at"])

    def test_bulk_delete_removes_tasks(self):
        ids = self.make_tasks()
        status, payload = self.request(
            "POST", "/api/tasks/bulk", {"ids": ids, "action": "delete"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["changed"]), 3)

        status, tasks = self.request("GET", "/api/tasks")
        self.assertEqual(status, 200)
        self.assertEqual(tasks, [])

    def test_bulk_priority_sets_priority(self):
        ids = self.make_tasks()
        status, payload = self.request(
            "POST",
            "/api/tasks/bulk",
            {"ids": ids, "action": "priority", "priority": "low"},
        )
        self.assertEqual(status, 200)
        for task in payload["changed"]:
            self.assertEqual(task["priority_name"], "low")

    def test_bulk_rejects_empty_ids(self):
        status, payload = self.request(
            "POST", "/api/tasks/bulk", {"ids": [], "action": "complete"}
        )
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_bulk_rejects_non_integer_ids(self):
        status, payload = self.request(
            "POST", "/api/tasks/bulk", {"ids": ["abc"], "action": "complete"}
        )
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_bulk_rejects_unknown_action(self):
        ids = self.make_tasks(1)
        status, payload = self.request(
            "POST", "/api/tasks/bulk", {"ids": ids, "action": "explode"}
        )
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_bulk_rejects_invalid_priority(self):
        ids = self.make_tasks(1)
        status, payload = self.request(
            "POST",
            "/api/tasks/bulk",
            {"ids": ids, "action": "priority", "priority": "urgent"},
        )
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_bulk_priority_requires_a_priority(self):
        ids = self.make_tasks(1)
        status, payload = self.request(
            "POST", "/api/tasks/bulk", {"ids": ids, "action": "priority"}
        )
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_page_exposes_bulk_controls(self):
        with urllib.request.urlopen(self.url("/"), timeout=5) as resp:
            body = resp.read().decode()
        self.assertIn('id="bulkBar"', body)
        self.assertIn('id="bulkComplete"', body)
        self.assertIn('id="bulkDelete"', body)
        self.assertIn("function selectedIds", body)
        self.assertIn('class="pick"', body)


class TrashAPITestCase(WebAPITestCase):
    """Tests for the trash endpoints."""

    def make_task(self, title="temporary"):
        _, task = self.request("POST", "/api/tasks", {"title": title})
        return task["id"]

    def test_delete_moves_the_task_to_the_trash(self):
        task_id = self.make_task()
        status, payload = self.request("DELETE", f"/api/tasks/{task_id}")
        self.assertEqual(status, 200)
        self.assertEqual(payload["deleted"], task_id)

        status, tasks = self.request("GET", "/api/tasks")
        self.assertEqual(status, 200)
        self.assertEqual(tasks, [])

    def test_deleted_task_is_not_fetchable(self):
        task_id = self.make_task()
        self.request("DELETE", f"/api/tasks/{task_id}")
        status, _ = self.request("GET", f"/api/tasks/{task_id}")
        self.assertEqual(status, 404)

    def test_trash_endpoint_lists_deleted_tasks(self):
        task_id = self.make_task("gone soon")
        self.request("DELETE", f"/api/tasks/{task_id}")
        status, tasks = self.request("GET", "/api/trash")
        self.assertEqual(status, 200)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["id"], task_id)
        self.assertTrue(tasks[0]["is_deleted"])

    def test_trash_endpoint_is_empty_by_default(self):
        status, tasks = self.request("GET", "/api/trash")
        self.assertEqual(status, 200)
        self.assertEqual(tasks, [])

    def test_restore_brings_the_task_back(self):
        task_id = self.make_task("resurrect me")
        self.request("DELETE", f"/api/tasks/{task_id}")
        status, payload = self.request(
            "POST", "/api/trash/restore", {"ids": [task_id]}
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["changed"]), 1)

        status, tasks = self.request("GET", "/api/tasks")
        self.assertEqual(status, 200)
        self.assertEqual([t["id"] for t in tasks], [task_id])

    def test_restore_skips_tasks_that_are_not_deleted(self):
        task_id = self.make_task("alive")
        status, payload = self.request(
            "POST", "/api/trash/restore", {"ids": [task_id]}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["changed"], [])

    def test_purge_removes_the_task_for_good(self):
        task_id = self.make_task()
        self.request("DELETE", f"/api/tasks/{task_id}")
        status, payload = self.request(
            "POST", "/api/trash/purge", {"ids": [task_id]}
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["changed"]), 1)

        status, tasks = self.request("GET", "/api/trash")
        self.assertEqual(status, 200)
        self.assertEqual(tasks, [])

    def test_delete_with_purge_query_removes_the_task_for_good(self):
        task_id = self.make_task()
        status, payload = self.request(
            "DELETE", f"/api/tasks/{task_id}?purge=1"
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["purged"], task_id)

        status, tasks = self.request("GET", "/api/trash")
        self.assertEqual(status, 200)
        self.assertEqual(tasks, [])

    def test_restore_rejects_an_empty_id_list(self):
        status, payload = self.request("POST", "/api/trash/restore", {"ids": []})
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_restore_rejects_non_integer_ids(self):
        status, payload = self.request(
            "POST", "/api/trash/restore", {"ids": ["abc"]}
        )
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_bulk_restore_action(self):
        ids = [self.make_task(f"task {i}") for i in range(3)]
        self.request("POST", "/api/tasks/bulk", {"ids": ids, "action": "delete"})
        status, payload = self.request(
            "POST", "/api/tasks/bulk", {"ids": ids, "action": "restore"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["changed"]), 3)

    def test_bulk_purge_action(self):
        ids = [self.make_task(f"task {i}") for i in range(3)]
        self.request("POST", "/api/tasks/bulk", {"ids": ids, "action": "delete"})
        status, payload = self.request(
            "POST", "/api/tasks/bulk", {"ids": ids, "action": "purge"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["changed"]), 3)

    def test_stats_report_the_trash_count(self):
        task_id = self.make_task()
        self.request("DELETE", f"/api/tasks/{task_id}")
        status, counts = self.request("GET", "/api/stats")
        self.assertEqual(status, 200)
        self.assertEqual(counts["trashed"], 1)
        self.assertEqual(counts["total"], 0)

    def test_page_exposes_the_trash_panel(self):
        with urllib.request.urlopen(self.url("/"), timeout=5) as resp:
            body = resp.read().decode()
        self.assertIn('id="trashList"', body)
        self.assertIn('id="trashHead"', body)
        self.assertIn("function renderTrash", body)
        self.assertIn("function toggleTrash", body)
        self.assertIn('data-act="restore"', body)
        self.assertIn('data-act="purge"', body)


if __name__ == "__main__":
    unittest.main()
