"""Command-line interface for the task tracker."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .models import PRIORITY_NAMES, STATUS_DONE, STATUS_OPEN, STATUSES, UNSET, ValidationError
from .storage import DUE_FILTERS, TaskStore

DEFAULT_DB = "tracker.db"

_PRIORITY_CHOICES = ", ".join(f"{name}({value})" for value, name in PRIORITY_NAMES.items())
_DUE_HELP = "due date: YYYY-MM-DD, YYYY-MM-DDTHH:MM, today, tomorrow, or none"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tracker",
        description="A small task tracker backed by SQLite.",
    )
    parser.add_argument(
        "--db",
        default=DEFAULT_DB,
        help=f"path to the SQLite database (default: {DEFAULT_DB})",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit machine-readable JSON instead of formatted text",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add", help="add a task")
    add.add_argument("title", help="task title")
    add.add_argument("--notes", default="", help="longer description")
    add.add_argument(
        "--priority",
        default="medium",
        help=f"priority: {_PRIORITY_CHOICES} (default: medium)",
    )
    add.add_argument("--due", default=None, help=_DUE_HELP)

    complete = sub.add_parser("complete", help="mark a task done")
    complete.add_argument("id", type=int, help="task id")

    reopen_cmd = sub.add_parser("reopen", help="mark a task open again")
    reopen_cmd.add_argument("id", type=int, help="task id")

    delete = sub.add_parser("delete", help="delete a task (it can be restored)")
    delete.add_argument("id", type=int, help="task id")

    restore = sub.add_parser("restore", help="bring a deleted task back")
    restore.add_argument("id", type=int, help="task id")

    trash = sub.add_parser("trash", help="list deleted tasks")
    trash.add_argument(
        "--ids",
        action="store_true",
        help="list the ids only, one per line",
    )

    purge = sub.add_parser("purge", help="delete a task permanently")
    purge.add_argument("id", type=int, help="task id")

    empty_trash = sub.add_parser("empty-trash", help="delete every trashed task")

    edit = sub.add_parser("edit", help="edit a task's fields")
    edit.add_argument("id", type=int, help="task id")
    edit.add_argument("--title")
    edit.add_argument("--notes")
    edit.add_argument("--priority")
    edit.add_argument(
        "--due",
        default=None,
        help=f"{_DUE_HELP} (use --clear-due to remove the due date)",
    )
    edit.add_argument(
        "--clear-due",
        action="store_true",
        help="remove the task's due date",
    )

    listing = sub.add_parser("list", help="list tasks")
    listing.add_argument("--status", choices=STATUSES, help="filter by status")
    listing.add_argument("--priority", help=f"filter by priority: {_PRIORITY_CHOICES}")
    listing.add_argument("--search", help="match against title and notes")
    listing.add_argument(
        "--due",
        help=f"filter by due date: {', '.join(DUE_FILTERS)}",
    )

    bulk_complete = sub.add_parser(
        "bulk-complete", help="mark several tasks done"
    )
    bulk_complete.add_argument(
        "ids", nargs="+", type=int, help="task ids to complete"
    )

    bulk_reopen = sub.add_parser(
        "bulk-reopen", help="mark several tasks open again"
    )
    bulk_reopen.add_argument("ids", nargs="+", type=int, help="task ids to reopen")

    bulk_delete = sub.add_parser("bulk-delete", help="delete several tasks")
    bulk_delete.add_argument("ids", nargs="+", type=int, help="task ids to delete")

    bulk_restore = sub.add_parser(
        "bulk-restore", help="bring several deleted tasks back"
    )
    bulk_restore.add_argument(
        "ids", nargs="+", type=int, help="task ids to restore"
    )

    bulk_priority = sub.add_parser(
        "bulk-priority", help="set the priority of several tasks"
    )
    bulk_priority.add_argument("ids", nargs="+", type=int, help="task ids to change")
    bulk_priority.add_argument(
        "--priority", required=True, help=f"new priority: {_PRIORITY_CHOICES}"
    )

    export = sub.add_parser("export", help="export tasks to Markdown or JSON")
    export.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="output format (default: markdown)",
    )
    export.add_argument("--status", choices=STATUSES, help="only export this status")
    export.add_argument("--priority", help=f"only export this priority: {_PRIORITY_CHOICES}")
    export.add_argument("--search", help="only export tasks matching this text")
    export.add_argument("--due", help=f"only export this due bucket: {', '.join(DUE_FILTERS)}")
    export.add_argument("--output", help="write to this file instead of stdout")

    sub.add_parser("stats", help="show task counts")
    return parser


def _markdown_escape(text: str) -> str:
    """Escape the characters that would break a Markdown table cell."""
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def _render_markdown(tasks) -> str:
    """Render tasks as a Markdown document, grouped by status."""
    lines = ["# Tasks", ""]

    for status, heading in ((STATUS_OPEN, "Open"), (STATUS_DONE, "Done")):
        group = [t for t in tasks if t.status == status]
        if not group:
            continue
        lines.append(f"## {heading}")
        lines.append("")
        lines.append("| ID | Task | Priority | Due | Notes |")
        lines.append("| --- | --- | --- | --- | --- |")
        for task in group:
            due = task.due_at or "—"
            if task.is_overdue:
                due += " (overdue)"
            elif task.is_due_today:
                due += " (today)"
            lines.append(
                "| "
                + " | ".join(
                    [
                        str(task.id),
                        _markdown_escape(task.title),
                        task.priority_name,
                        _markdown_escape(due),
                        _markdown_escape(task.notes),
                    ]
                )
                + " |"
            )
        lines.append("")

    if not tasks:
        lines.append("_No tasks._")
        lines.append("")

    return "\n".join(lines)


def _format_task(task, *, verbose: bool) -> str:
    marker = "x" if task.is_done else " "
    line = f"[{marker}] #{task.id:<3} {task.title}  ({task.priority_name})"
    if task.due_at:
        flag = ""
        if task.is_overdue:
            flag = " OVERDUE"
        elif task.is_due_today:
            flag = " DUE TODAY"
        line += f"  due {task.due_at}{flag}"
    if verbose:
        line += f"\n      notes: {task.notes}" if task.notes else ""
        line += f"\n      created: {task.created_at}"
        if task.completed_at:
            line += f"\n      completed: {task.completed_at}"
    return line


def _run_bulk(store, args) -> int:
    """Run one of the bulk commands and report what changed."""
    if args.command == "bulk-complete":
        changed = store.bulk_update(args.ids, status=STATUS_DONE)
        verb = "completed"
    elif args.command == "bulk-reopen":
        changed = store.bulk_update(args.ids, status=STATUS_OPEN)
        verb = "reopened"
    elif args.command == "bulk-priority":
        changed = store.bulk_update(args.ids, priority=args.priority)
        verb = "updated"
    elif args.command == "bulk-restore":
        changed = store.bulk_restore(args.ids)
        verb = "restored"
    else:
        changed = store.bulk_delete(args.ids)
        verb = "deleted"

    if args.json:
        print(json.dumps({"changed": [t.to_dict() for t in changed]}, indent=2))
    else:
        for task in changed:
            print(f"{verb} #{task.id} {task.title}")
        print(f"\n{len(changed)} task(s) {verb}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    store = TaskStore(args.db)

    try:
        if args.command == "add":
            task = store.add(
                args.title, notes=args.notes, priority=args.priority, due_at=args.due
            )
            if args.json:
                print(json.dumps(task.to_dict(), indent=2))
            else:
                print(f"added #{task.id} {task.title} ({task.priority_name})")
            return 0

        if args.command == "complete":
            task = store.complete(args.id)
            if args.json:
                print(json.dumps(task.to_dict(), indent=2))
            else:
                print(f"completed #{task.id} {task.title}")
            return 0

        if args.command == "reopen":
            task = store.reopen(args.id)
            if args.json:
                print(json.dumps(task.to_dict(), indent=2))
            else:
                print(f"reopened #{task.id} {task.title}")
            return 0

        if args.command == "delete":
            task = store.require(args.id)
            store.delete(args.id)
            if args.json:
                print(json.dumps({"deleted": task.id, "title": task.title}))
            else:
                print(f"deleted #{task.id} {task.title}")
            return 0

        if args.command == "restore":
            task = store.restore(args.id)
            if args.json:
                print(json.dumps(task.to_dict()))
            else:
                print(f"restored #{task.id} {task.title}")
            return 0

        if args.command == "trash":
            tasks = store.trash()
            if args.json:
                print(json.dumps([t.to_dict() for t in tasks], indent=2))
            elif args.ids:
                for task in tasks:
                    print(task.id)
            elif not tasks:
                print("trash is empty")
            else:
                for task in tasks:
                    print(f"[ ] #{task.id:<3} {task.title}  (deleted {task.deleted_at})")
                print(f"\n{len(tasks)} task(s) in the trash")
            return 0

        if args.command == "purge":
            task = store.get(args.id, include_deleted=True)
            if task is None:
                raise ValidationError(f"no task with id {args.id}")
            store.purge(args.id)
            if args.json:
                print(json.dumps({"purged": task.id, "title": task.title}))
            else:
                print(f"purged #{task.id} {task.title}")
            return 0

        if args.command == "empty-trash":
            tasks = store.empty_trash()
            if args.json:
                print(json.dumps({"purged": [t.id for t in tasks]}))
            else:
                for task in tasks:
                    print(f"purged #{task.id} {task.title}")
                print(f"\n{len(tasks)} task(s) purged")
            return 0

        if args.command == "edit":
            if args.clear_due:
                due_at: str | None | object = None
            elif args.due is not None:
                due_at = args.due
            else:
                due_at = UNSET
            task = store.update(
                args.id,
                title=args.title,
                notes=args.notes,
                priority=args.priority,
                due_at=due_at,
            )
            if args.json:
                print(json.dumps(task.to_dict(), indent=2))
            else:
                print(f"updated #{task.id} {task.title}")
            return 0

        if args.command == "list":
            tasks = store.list(
                status=args.status,
                priority=args.priority,
                search=args.search,
                due=args.due,
            )
            if args.json:
                print(json.dumps([t.to_dict() for t in tasks], indent=2))
            elif not tasks:
                print("no tasks")
            else:
                for task in tasks:
                    print(_format_task(task, verbose=True))
                print(f"\n{len(tasks)} task(s)")
            return 0

        if args.command in (
            "bulk-complete",
            "bulk-reopen",
            "bulk-priority",
            "bulk-delete",
            "bulk-restore",
        ):
            return _run_bulk(store, args)

        if args.command == "export":
            tasks = store.list(
                status=args.status,
                priority=args.priority,
                search=args.search,
                due=args.due,
            )
            if args.format == "json":
                text = json.dumps([t.to_dict() for t in tasks], indent=2)
            else:
                text = _render_markdown(tasks)
            if args.output:
                Path(args.output).write_text(text, encoding="utf-8")
                print(f"exported {len(tasks)} task(s) to {args.output}")
            else:
                print(text)
            return 0

        if args.command == "stats":
            counts = store.counts()
            if args.json:
                print(json.dumps(counts, indent=2))
            else:
                print(f"total:  {counts['total']}")
                print(f"open:   {counts['open']}")
                print(f"done:   {counts['done']}")
                for name, count in counts["by_priority"].items():
                    print(f"  {name:<7} {count}")
                due = counts.get("by_due", {})
                if due:
                    print("due:")
                    for name in ("overdue", "today", "week", "none"):
                        print(f"  {name:<7} {due.get(name, 0)}")
                trashed = counts.get("trashed", 0)
                if trashed:
                    print(f"trash: {trashed}")
            return 0

        return 1
    except ValidationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())
