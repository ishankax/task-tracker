"""A tiny zero-dependency web UI for the task tracker.

Serves a single-page UI backed by a JSON API, using only the standard
library's `http.server`. Intended for local use, not for the public internet.
"""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .models import STATUS_DONE, STATUS_OPEN, UNSET, ValidationError
from .storage import TaskStore

# Cap on request bodies. Titles and notes are bounded at 200 and 4000 chars,
# so anything approaching this limit is a mistake or an attack.
MAX_BODY_BYTES = 64 * 1024

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Task Tracker</title>
<style>
  :root {
    --bg: #12131a; --panel: #1b1d27; --edge: #2b2e3d; --text: #e6e7ee;
    --muted: #9296ab; --accent: #7aa2f7; --done: #565f89; --danger: #f7768e;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--text);
    font: 15px/1.55 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
  }
  .wrap { max-width: 780px; margin: 0 auto; padding: 32px 20px 64px; }
  h1 { font-size: 22px; margin: 0 0 4px; letter-spacing: -0.01em; }
  .sub { color: var(--muted); font-size: 13px; margin-bottom: 24px; }
  form.add { display: flex; gap: 8px; margin-bottom: 20px; flex-wrap: wrap; }
  input, select, button, textarea {
    font: inherit; color: var(--text); background: var(--panel);
    border: 1px solid var(--edge); border-radius: 8px; padding: 9px 11px;
  }
  input:focus, select:focus, textarea:focus { outline: 2px solid var(--accent); outline-offset: -1px; }
  input.grow { flex: 1 1 260px; min-width: 0; }
  button { cursor: pointer; }
  button.primary { background: var(--accent); color: #0e1017; border-color: var(--accent); font-weight: 600; }
  button.link {
    background: none; border: none; color: var(--muted); padding: 4px 6px;
    font-size: 13px; border-radius: 6px;
  }
  button.link:hover { color: var(--text); background: #232634; }
  button.link.danger:hover { color: var(--danger); }
  .bar { display: flex; gap: 8px; align-items: center; margin-bottom: 14px; flex-wrap: wrap; }
  .counts { margin-left: auto; color: var(--muted); font-size: 13px; }
  .counts b { color: var(--text); }
  ul { list-style: none; margin: 0; padding: 0; }
  li.task {
    display: flex; gap: 12px; align-items: flex-start; padding: 12px 14px;
    background: var(--panel); border: 1px solid var(--edge);
    border-radius: 10px; margin-bottom: 8px;
  }
  li.task.done .title { text-decoration: line-through; color: var(--done); }
  .title { font-weight: 500; }
  .meta { color: var(--muted); font-size: 12.5px; margin-top: 3px; display: flex; gap: 8px; flex-wrap: wrap; }
  .tag {
    border-radius: 999px; padding: 1px 8px; font-size: 11.5px; font-weight: 600;
    letter-spacing: 0.02em; text-transform: uppercase;
  }
  .tag.high { background: #4a2531; color: #ff9eb5; }
  .tag.medium { background: #403524; color: #e0af68; }
  .tag.low { background: #243a2e; color: #73d6a0; }
  .due { border-radius: 999px; padding: 1px 8px; font-size: 11.5px; font-weight: 600; }
  .due.overdue { background: #4a2531; color: #ff9eb5; }
  .due.today { background: #4a4023; color: #e0af68; }
  .due.soon { background: #26304a; color: #9dc0f7; }
  li.task.overdue .title { color: #ff9eb5; }
  li.task.due-today .title { color: #e0af68; }
  .actions { margin-left: auto; display: flex; gap: 2px; flex-shrink: 0; }
  .pick { margin: 0 10px 0 2px; flex-shrink: 0; accent-color: #7aa2f7; }
  .bulk-bar {
    display: none; align-items: center; gap: 8px;
    background: #1b1f2a; border: 1px solid #2c3140; border-radius: 10px;
    padding: 8px 12px; margin-bottom: 10px; font-size: 13.5px;
  }
  .bulk-bar.open { display: flex; }
  .bulk-bar button {
    background: #262b38; color: var(--text); border: 1px solid #39404f;
    border-radius: 7px; padding: 4px 10px; cursor: pointer; font-size: 13px;
  }
  .bulk-bar button:hover { background: #313747; }
  .bulk-bar button.danger { color: #ff9eb5; border-color: #6b3242; }
  .empty { color: var(--muted); text-align: center; padding: 40px 0; }
  .trash-head {
    display: flex; align-items: center; gap: 10px; margin: 26px 0 10px;
    color: var(--muted); font-size: 13px; cursor: pointer; user-select: none;
  }
  .trash-head:hover { color: var(--text); }
  .trash-head .caret { font-size: 11px; }
  .trash-head b { color: var(--text); }
  li.trashed .title { color: var(--muted); text-decoration: line-through; }
  li.trashed { border-style: dashed; }
  li.trashed .actions button { color: var(--muted); }
  .err {
    background: #3b1f27; border: 1px solid #6b3242; color: #ff9eb5;
    padding: 9px 12px; border-radius: 8px; margin-bottom: 14px; font-size: 13.5px;
  }
  .modal {
    position: fixed; inset: 0; background: rgba(8,9,13,.72); display: none;
    align-items: center; justify-content: center; padding: 20px; z-index: 10;
  }
  .modal.open { display: flex; }
  .sheet {
    background: var(--panel); border: 1px solid var(--edge); border-radius: 12px;
    padding: 20px; width: 100%; max-width: 440px;
  }
  .sheet h2 { font-size: 16px; margin: 0 0 14px; }
  .field { margin-bottom: 12px; }
  .field label { display: block; font-size: 12.5px; color: var(--muted); margin-bottom: 5px; }
  .field input, .field textarea, .field select { width: 100%; }
  .field textarea { resize: vertical; min-height: 74px; }
  .sheet .row { display: flex; gap: 8px; justify-content: flex-end; margin-top: 16px; }
</style>
</head>
<body>
<div class="wrap">
  <h1>Task Tracker</h1>
  <div class="sub">Local, single-user, SQLite-backed.</div>

  <div id="err" class="err" hidden></div>

  <form class="add" id="addForm">
    <input class="grow" id="title" placeholder="What needs doing?" autocomplete="off" required>
    <select id="priority">
      <option value="high">high</option>
      <option value="medium" selected>medium</option>
      <option value="low">low</option>
    </select>
    <input id="due" type="date" title="due date" style="width:150px">
    <button class="primary" type="submit">Add task</button>
  </form>

  <div class="bar">
    <select id="filterStatus">
      <option value="">all statuses</option>
      <option value="open">open</option>
      <option value="done">done</option>
    </select>
    <select id="filterPriority">
      <option value="">all priorities</option>
      <option value="high">high</option>
      <option value="medium">medium</option>
      <option value="low">low</option>
    </select>
    <select id="filterDue">
      <option value="">any due date</option>
      <option value="overdue">overdue</option>
      <option value="today">due today</option>
      <option value="week">due this week</option>
      <option value="none">no due date</option>
    </select>
    <input id="search" placeholder="search..." autocomplete="off" style="width:170px">
    <span class="counts" id="counts"></span>
  </div>

  <div class="bulk-bar" id="bulkBar">
    <span><b id="bulkCount">0</b> selected</span>
    <button type="button" id="bulkComplete">complete</button>
    <button type="button" id="bulkReopen">reopen</button>
    <button type="button" id="bulkDelete" class="danger">delete</button>
    <button type="button" id="bulkClear">clear</button>
  </div>

  <ul id="list"></ul>

  <div class="trash-head" id="trashHead" role="button" tabindex="0"
       aria-expanded="false" aria-controls="trashList">
    <span class="caret" id="trashCaret">&#9656;</span>
    <span>Trash <b id="trashCount">0</b></span>
    <span id="trashEmpty" style="opacity:.7"></span>
  </div>
  <ul id="trashList" hidden></ul>
</div>

<div class="modal" id="editModal">
  <div class="sheet">
    <h2>Edit task</h2>
    <div class="field">
      <label for="eTitle">Title</label>
      <input id="eTitle" autocomplete="off">
    </div>
    <div class="field">
      <label for="eNotes">Notes</label>
      <textarea id="eNotes"></textarea>
    </div>
    <div class="field">
      <label for="ePriority">Priority</label>
      <select id="ePriority">
        <option value="high">high</option>
        <option value="medium">medium</option>
        <option value="low">low</option>
      </select>
    </div>
    <div class="field">
      <label for="eDue">Due date</label>
      <input id="eDue" type="date">
    </div>
    <div class="row">
      <button type="button" id="eCancel">Cancel</button>
      <button type="button" class="primary" id="eSave">Save</button>
    </div>
  </div>
</div>

<script>
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function showError(msg) {
  const el = $("err");
  if (!msg) { el.hidden = true; return; }
  el.textContent = msg;
  el.hidden = false;
}

async function api(path, options) {
  const res = await fetch(path, options);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

function dueBadge(t) {
  if (!t.due_at) return "";
  let cls = "soon";
  let label = "due " + t.due_date;
  if (t.is_overdue) { cls = "overdue"; label = "overdue " + t.due_date; }
  else if (t.is_due_today) { cls = "today"; label = "due today"; }
  return `<span class="due ${cls}">${esc(label)}</span>`;
}

function render(tasks) {
  const list = $("list");
  if (!tasks.length) {
    list.innerHTML = '<li class="empty">No tasks here yet.</li>';
    return;
  }
  list.innerHTML = tasks.map((t) => `
    <li class="task ${t.status === "done" ? "done" : ""} ${t.is_overdue ? "overdue" : ""} ${t.is_due_today ? "due-today" : ""}">
      <input type="checkbox" class="pick" data-id="${t.id}" aria-label="select ${esc(t.title)}">
      <div style="min-width:0">
        <div class="title">${esc(t.title)}</div>
        <div class="meta">
          <span class="tag ${esc(t.priority_name)}">${esc(t.priority_name)}</span>
          <span>#${t.id}</span>
          ${dueBadge(t)}
          ${t.notes ? `<span>${esc(t.notes)}</span>` : ""}
        </div>
      </div>
      <div class="actions">
        <button class="link" data-act="edit" data-id="${t.id}">edit</button>
        <button class="link" data-act="toggle" data-id="${t.id}">
          ${t.status === "done" ? "reopen" : "complete"}
        </button>
        <button class="link danger" data-act="delete" data-id="${t.id}">delete</button>
      </div>
    </li>`).join("");
}

function selectedIds() {
  return Array.from(document.querySelectorAll(".pick:checked")).map((el) => Number(el.dataset.id));
}

function renderTrash(tasks) {
  const list = $("trashList");
  $("trashCount").textContent = tasks.length;
  $("trashEmpty").textContent = tasks.length ? "" : "(empty)";
  if (!tasks.length) {
    list.innerHTML = "";
    return;
  }
  list.innerHTML = tasks.map((t) => `
    <li class="task trashed">
      <div style="min-width:0">
        <div class="title">${esc(t.title)}</div>
        <div class="meta">
          <span class="tag ${esc(t.priority_name)}">${esc(t.priority_name)}</span>
          <span>#${t.id}</span>
          <span>deleted ${esc(t.deleted_at || "")}</span>
        </div>
      </div>
      <div class="actions">
        <button class="link" data-act="restore" data-id="${t.id}">restore</button>
        <button class="link danger" data-act="purge" data-id="${t.id}">purge</button>
      </div>
    </li>`).join("");
}

function toggleTrash() {
  const list = $("trashList");
  const open = list.hasAttribute("hidden");
  if (open) { list.removeAttribute("hidden"); } else { list.setAttribute("hidden", ""); }
  $("trashHead").setAttribute("aria-expanded", String(open));
  $("trashCaret").innerHTML = open ? "&#9662;" : "&#9656;";
}

function updateBulkBar() {
  const ids = selectedIds();
  const bar = $("bulkBar");
  bar.classList.toggle("open", ids.length > 0);
  $("bulkCount").textContent = ids.length;
}

async function bulk(action) {
  const ids = selectedIds();
  if (!ids.length) return;
  if (action === "delete" && !confirm(`Delete ${ids.length} task(s)?`)) return;
  try {
    await api("/api/tasks/bulk", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids, action }),
    });
    document.querySelectorAll(".pick:checked").forEach((el) => { el.checked = false; });
    updateBulkBar();
    refresh();
  } catch (e) { showError(e.message); }
}

async function refresh() {
  const params = new URLSearchParams();
  if ($("filterStatus").value) params.set("status", $("filterStatus").value);
  if ($("filterPriority").value) params.set("priority", $("filterPriority").value);
  if ($("filterDue").value) params.set("due", $("filterDue").value);
  if ($("search").value.trim()) params.set("search", $("search").value.trim());
  try {
    const [tasks, counts, trashed] = await Promise.all([
      api("/api/tasks?" + params),
      api("/api/stats"),
      api("/api/trash"),
    ]);
    render(tasks);
    renderTrash(trashed);
    updateBulkBar();
    const due = counts.by_due || {};
    $("counts").innerHTML =
      `<b>${counts.open}</b> open &middot; <b>${counts.done}</b> done &middot; <b>${counts.total}</b> total`
      + ` &middot; <b>${due.overdue || 0}</b> overdue &middot; <b>${due.today || 0}</b> due today`;
    showError("");
  } catch (e) {
    showError(e.message);
  }
}

$("addForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const title = $("title").value.trim();
  if (!title) return;
  const payload = { title, priority: $("priority").value };
  if ($("due").value) payload.due_at = $("due").value;
  try {
    await api("/api/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    $("title").value = "";
    $("due").value = "";
    refresh();
  } catch (e) { showError(e.message); }
});

$("list").addEventListener("change", (e) => {
  if (e.target.classList.contains("pick")) updateBulkBar();
});

$("list").addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-act]");
  if (!btn) return;
  const id = btn.dataset.id;
  try {
    if (btn.dataset.act === "toggle") {
      const t = await api("/api/tasks/" + id);
      await api("/api/tasks/" + id, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: t.status === "done" ? "open" : "done" }),
      });
    } else if (btn.dataset.act === "edit") {
      await openEdit(id);
    } else {
      await api("/api/tasks/" + id, { method: "DELETE" });
    }
    refresh();
  } catch (err) { showError(err.message); }
});

$("trashList").addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-act]");
  if (!btn) return;
  const id = btn.dataset.id;
  const act = btn.dataset.act;
  if (act === "purge" && !confirm("Permanently delete this task?")) return;
  try {
    await api("/api/trash/" + (act === "restore" ? "restore" : "purge"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids: [Number(id)] }),
    });
    refresh();
  } catch (err) { showError(err.message); }
});

$("trashHead").addEventListener("click", toggleTrash);
$("trashHead").addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggleTrash(); }
});

$("bulkComplete").addEventListener("click", () => bulk("complete"));
$("bulkReopen").addEventListener("click", () => bulk("reopen"));
$("bulkDelete").addEventListener("click", () => bulk("delete"));
$("bulkClear").addEventListener("click", () => {
  document.querySelectorAll(".pick:checked").forEach((el) => { el.checked = false; });
  updateBulkBar();
});

let editingId = null;

async function openEdit(id) {
  const t = await api("/api/tasks/" + id);
  editingId = id;
  $("eTitle").value = t.title;
  $("eNotes").value = t.notes;
  $("ePriority").value = t.priority_name;
  $("eDue").value = t.due_date || "";
  $("editModal").classList.add("open");
  $("eTitle").focus();
}

function closeEdit() {
  editingId = null;
  $("editModal").classList.remove("open");
}

$("eCancel").addEventListener("click", closeEdit);

$("editModal").addEventListener("click", (e) => {
  if (e.target === $("editModal")) closeEdit();
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && $("editModal").classList.contains("open")) closeEdit();
});

$("eSave").addEventListener("click", async () => {
  if (editingId === null) return;
  const title = $("eTitle").value.trim();
  if (!title) { showError("title must not be empty"); return; }
  try {
    await api("/api/tasks/" + editingId, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title,
        notes: $("eNotes").value,
        priority: $("ePriority").value,
        due_at: $("eDue").value || null,
      }),
    });
    closeEdit();
    refresh();
  } catch (err) { showError(err.message); }
});

for (const id of ["filterStatus", "filterPriority", "filterDue"]) {
  $(id).addEventListener("change", refresh);
}
$("search").addEventListener("input", () => {
  clearTimeout(window.__t);
  window.__t = setTimeout(refresh, 200);
});

refresh();
</script>
</body>
</html>
"""


class TrackerHandler(BaseHTTPRequestHandler):
    """Request handler for the JSON API and the single-page UI."""

    server_version = "Tracker/1.0"
    store: TaskStore

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("[tracker] %s - %s\n" % (self.address_string(), fmt % args))

    # -- helpers ---------------------------------------------------------

    def _send_json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_page(self) -> None:
        body = PAGE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        if length > MAX_BODY_BYTES:
            raise ValidationError(
                f"request body too large (max {MAX_BODY_BYTES} bytes)"
            )
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"invalid JSON body: {exc}") from exc
        if not isinstance(data, dict):
            raise ValidationError("request body must be a JSON object")
        return data

    # -- routes ----------------------------------------------------------

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)

        if parsed.path == "/":
            self._send_page()
            return

        if parsed.path == "/api/tasks":
            try:
                tasks = self.store.list(
                    status=(query.get("status") or [None])[0],
                    priority=(query.get("priority") or [None])[0],
                    search=(query.get("search") or [None])[0],
                    due=(query.get("due") or [None])[0],
                )
            except ValidationError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            self._send_json([t.to_dict() for t in tasks])
            return

        if parsed.path == "/api/trash":
            tasks = self.store.trash()
            self._send_json([t.to_dict() for t in tasks])
            return

        if parsed.path == "/api/stats":
            self._send_json(self.store.counts())
            return

        if parsed.path.startswith("/api/tasks/"):
            task_id = self._parse_id(parsed.path)
            task = self.store.get(task_id)
            if task is None:
                self._send_json({"error": f"no task with id {task_id}"}, 404)
                return
            self._send_json(task.to_dict())
            return

        self._send_json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/tasks/bulk":
            self._handle_bulk()
            return
        if parsed.path == "/api/trash/restore":
            self._handle_trash_action("restore")
            return
        if parsed.path == "/api/trash/purge":
            self._handle_trash_action("purge")
            return
        if parsed.path != "/api/tasks":
            self._send_json({"error": "not found"}, 404)
            return
        try:
            data = self._read_json()
            task = self.store.add(
                data.get("title", ""),
                notes=data.get("notes", ""),
                priority=data.get("priority", "medium"),
                due_at=self._due_from_payload(data),
            )
        except ValidationError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        self._send_json(task.to_dict(), 201)

    def _handle_trash_action(self, action: str) -> None:
        """Restore or purge the tasks named in the request body.

        The body is `{"ids": [1, 2]}`. Ids that are not in the trash are
        skipped, so a stale id list does not fail the whole request.
        """
        try:
            data = self._read_json()
        except ValidationError as exc:
            self._send_json({"error": str(exc)}, 400)
            return

        ids = data.get("ids")
        if not isinstance(ids, list) or not ids:
            self._send_json({"error": "ids must be a non-empty list"}, 400)
            return
        try:
            ids = [int(task_id) for task_id in ids]
        except (TypeError, ValueError):
            self._send_json({"error": "ids must be a list of integers"}, 400)
            return

        if action == "restore":
            changed = self.store.bulk_restore(ids)
        else:
            changed = self.store.bulk_purge(ids)

        self._send_json({"changed": [task.to_dict() for task in changed]})

    def _handle_bulk(self) -> None:
        """Apply one action to several tasks.

        The body is `{"ids": [1, 2], "action": "complete"}`. Ids that do not
        exist are skipped rather than failing the whole request, matching
        the CLI's bulk commands.
        """
        try:
            data = self._read_json()
        except ValidationError as exc:
            self._send_json({"error": str(exc)}, 400)
            return

        ids = data.get("ids")
        if not isinstance(ids, list) or not ids:
            self._send_json({"error": "ids must be a non-empty list"}, 400)
            return
        try:
            ids = [int(task_id) for task_id in ids]
        except (TypeError, ValueError):
            self._send_json({"error": "ids must be a list of integers"}, 400)
            return

        action = data.get("action", "complete")
        try:
            if action == "complete":
                changed = self.store.bulk_update(ids, status=STATUS_DONE)
            elif action == "reopen":
                changed = self.store.bulk_update(ids, status=STATUS_OPEN)
            elif action == "delete":
                changed = self.store.bulk_delete(ids)
            elif action == "restore":
                changed = self.store.bulk_restore(ids)
            elif action == "purge":
                changed = self.store.bulk_purge(ids)
            elif action == "priority":
                if "priority" not in data:
                    self._send_json(
                        {"error": "the priority action needs a priority"}, 400
                    )
                    return
                changed = self.store.bulk_update(ids, priority=data["priority"])
            else:
                self._send_json(
                    {
                        "error": "action must be complete, reopen, delete,"
                        " restore, purge or priority"
                    },
                    400,
                )
                return
        except ValidationError as exc:
            self._send_json({"error": str(exc)}, 400)
            return

        self._send_json({"changed": [task.to_dict() for task in changed]})

    def do_PATCH(self) -> None:
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/tasks/"):
            self._send_json({"error": "not found"}, 404)
            return
        try:
            task_id = self._parse_id(parsed.path)
        except ValidationError as exc:
            self._send_json({"error": str(exc)}, 400)
            return

        if self.store.get(task_id) is None:
            self._send_json({"error": f"no task with id {task_id}"}, 404)
            return

        try:
            data = self._read_json()
            task = self.store.update(
                task_id,
                title=data.get("title"),
                notes=data.get("notes"),
                priority=data.get("priority"),
                status=data.get("status"),
                due_at=self._due_from_payload(data),
            )
        except ValidationError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        self._send_json(task.to_dict())

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/tasks/"):
            self._send_json({"error": "not found"}, 404)
            return
        try:
            task_id = self._parse_id(parsed.path)
        except ValidationError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        try:
            task = self.store.require(task_id)
        except ValidationError:
            self._send_json({"error": f"no task with id {task_id}"}, 404)
            return

        # A plain DELETE moves the task to the trash, where it can be
        # restored. `?purge=1` removes it for good.
        purge = (parse_qs(parsed.query).get("purge") or [""])[0].lower() in (
            "1",
            "true",
            "yes",
        )
        if purge:
            self.store.purge(task_id)
            self._send_json({"purged": task.id, "title": task.title})
            return

        self.store.delete(task_id)
        self._send_json({"deleted": task.id, "title": task.title})

    @staticmethod
    def _due_from_payload(data: dict):
        """Read a due date out of a request body.

        An absent key means "leave the due date alone"; an explicit `null`
        means "clear it". The distinction matters on PATCH.
        """
        if "due_at" not in data and "due" not in data:
            return UNSET
        if "due_at" in data:
            value = data["due_at"]
        else:
            value = data["due"]
        return None if value is None else str(value)

    @staticmethod
    def _parse_id(path: str) -> int:
        raw = path.rsplit("/", 1)[-1]
        try:
            return int(raw)
        except ValueError as exc:
            raise ValidationError(f"invalid task id {raw!r}") from exc


def serve(db_path: str, host: str = "127.0.0.1", port: int = 8000) -> None:
    """Run the tracker web UI until interrupted."""
    store = TaskStore(db_path)
    handler = type("BoundHandler", (TrackerHandler,), {"store": store})
    httpd = ThreadingHTTPServer((host, port), handler)
    print(f"tracker running at http://{host}:{port}  (db: {db_path})")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
    finally:
        httpd.server_close()
        store.close()


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="tracker.web", description="Task tracker web UI")
    parser.add_argument("--db", default="tracker.db", help="path to the SQLite database")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    serve(args.db, args.host, args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
