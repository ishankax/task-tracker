# tracker

A small task tracker with two front ends over one SQLite store. Python 3
standard library only — no install step, no third-party dependencies.

```
src/tracker/
├── models.py    Task dataclass, priority/status vocabulary, validation
├── storage.py   TaskStore — SQLite CRUD, thread-safe
├── cli.py       command line interface
└── web.py       JSON API + single-page UI on http.server
```

## CLI

```bash
export PYTHONPATH=src

python3 -m tracker.cli --db tracker.db add "Ship the release" --priority high
python3 -m tracker.cli --db tracker.db add "Draft the memo" --due 2026-12-01
python3 -m tracker.cli --db tracker.db list
python3 -m tracker.cli --db tracker.db list --status open --search bug
python3 -m tracker.cli --db tracker.db list --due overdue
python3 -m tracker.cli --db tracker.db complete 1
python3 -m tracker.cli --db tracker.db bulk-complete 1 2 3
python3 -m tracker.cli --db tracker.db export --format markdown
python3 -m tracker.cli --db tracker.db stats
python3 -m tracker.cli --db tracker.db --json list   # machine-readable
```

Commands: `add`, `list`, `edit`, `complete`, `reopen`, `delete`, `restore`,
`trash`, `purge`, `empty-trash`, `stats`, `export`, and the bulk commands
`bulk-complete`, `bulk-reopen`, `bulk-priority`, `bulk-delete`,
`bulk-restore`. Add `--json` before the subcommand for JSON output on any of
them.

Priorities are `high`, `medium` (default), `low` — or the codes `1`, `2`, `3`.

## Undoable deletes

Deleting a task does not destroy it. The task moves to a trash and can be
brought back:

```bash
python3 -m tracker.cli --db tracker.db delete 1        # to the trash
python3 -m tracker.cli --db tracker.db trash            # see what is there
python3 -m tracker.cli --db tracker.db restore 1        # bring it back
python3 -m tracker.cli --db tracker.db purge 1          # remove for good
python3 -m tracker.cli --db tracker.db empty-trash      # clear the whole trash
```

Deleted tasks are hidden from `list`, from the counts and from the due-date
filters, so a deleted task never shows up as overdue. `trash --ids` prints
just the ids, which is handy for scripting a restore.

## Due dates

A task can carry a due date, given as `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM`, or
as the keyword `today` or `tomorrow`. `--due none` (or `--clear-due` on
`edit`) removes it.

Due dates drive the order of the list — soonest first, undated last — and
the `--due` filter, whose values are `overdue`, `today`, `week`, `none` and
`any`. Only open tasks count as overdue; a task due today is not overdue. A
date-only due date means "due that day" and sorts after a timed task on the
same day.

Search matches each word separately, so a multi-word query finds a task whose
title and notes contain the words between them, in any order.

## Bulk operations and export

The bulk commands apply one change to several tasks at once, in a single
transaction. Ids that do not exist are skipped rather than aborting the
whole operation:

```bash
python3 -m tracker.cli --db tracker.db bulk-complete 1 2 3
python3 -m tracker.cli --db tracker.db bulk-priority 4 5 --priority low
python3 -m tracker.cli --db tracker.db bulk-delete 6 7
```

`export` writes the filtered task list as Markdown (grouped by status, in a
table) or JSON, to stdout or to a file:

```bash
python3 -m tracker.cli --db tracker.db export --format markdown --output tasks.md
python3 -m tracker.cli --db tracker.db export --format json --status open
```

It accepts the same filters as `list`.

## Web UI

```bash
export PYTHONPATH=src
python3 -m tracker.web --db tracker.db --port 8000
```

Then open <http://127.0.0.1:8000>.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/` | the single-page UI |
| GET | `/api/tasks` | list; accepts `status`, `priority`, `search`, `due` |
| POST | `/api/tasks` | create — `{title, notes, priority, due_at}` |
| POST | `/api/tasks/bulk` | apply one action to several tasks — `{ids, action}` |
| GET | `/api/tasks/{id}` | fetch one |
| PATCH | `/api/tasks/{id}` | update any subset of fields |
| DELETE | `/api/tasks/{id}` | move to the trash; `?purge=1` removes for good |
| GET | `/api/trash` | list the deleted tasks |
| POST | `/api/trash/restore` | bring tasks back — `{ids}` |
| POST | `/api/trash/purge` | remove tasks for good — `{ids}` |
| GET | `/api/stats` | counts by status, priority and due bucket |

`/api/tasks/bulk` takes `{"ids": [1, 2], "action": "complete"}`, where the
action is `complete`, `reopen`, `delete`, `restore`, `purge` or `priority`
(with a `priority` field). Ids that do not exist are skipped rather than
failing the request.

The UI escapes all task text before rendering, so titles and notes are safe to
contain markup. Tasks can be added, edited (title, notes, priority, due date),
completed, reopened, and deleted; the list can be filtered by status,
priority and due date and searched by text. Overdue tasks are highlighted.
Every task row has a checkbox, and a bulk action bar appears once something
is selected.

Deleted tasks are not gone: they move to a collapsible **Trash** panel at the
bottom of the page, where each one can be restored or purged for good.

Status codes: `400` for a malformed id or an invalid field value, `404` when
the task does not exist.

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

302 tests covering storage, the CLI, and the HTTP API (the API tests run against
a real server on an ephemeral port).

## Notes

`TaskStore` holds one SQLite connection guarded by an `RLock`, because
`ThreadingHTTPServer` serves each request on its own thread.

This is a local, single-user tool. The web server binds to `127.0.0.1` by
default and has no authentication — do not expose it to a network.

See `HANDOFF.md` for sandbox-specific notes.
