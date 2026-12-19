#!/usr/bin/env python3
"""Update the stored last-modified time in the export-files database.

For each given file inside the watched folder, set the database row to the
file's current last-modified time. The file itself is not changed.
Python standard library only.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

DEFAULT_ROOT = Path(r"G:\My Drive\Pictures\Export")
DEFAULT_DB = (
    Path(__file__).resolve().parent.parent.parent / "export-files" / "files.db"
)


def open_database(db_path: Path) -> sqlite3.Connection:
    """Open the database and create the files table if needed."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS files ("
        "path TEXT PRIMARY KEY, "
        "modified_ns INTEGER NOT NULL, "
        "current_title TEXT, "
        "previous_title TEXT)"
    )
    columns = {row[1] for row in connection.execute("PRAGMA table_info(files)")}
    if "current_title" not in columns:
        connection.execute("ALTER TABLE files ADD COLUMN current_title TEXT")
    if "previous_title" not in columns:
        connection.execute("ALTER TABLE files ADD COLUMN previous_title TEXT")
    return connection


def read_list(list_path: Path) -> list[Path]:
    """Read file paths from a text file, one path per line."""
    paths: list[Path] = []
    text = list_path.read_text(encoding="utf-8-sig")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        paths.append(Path(line).expanduser())
    return paths


def status_label(status: str) -> str:
    return {
        "updated": "updated database",
        "unchanged": "unchanged (time already matches)",
        "would-update": "would update database",
        "skipped": "skipped",
    }[status]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Update the stored last-modified time in the export-files "
            "database for the given files."
        )
    )
    parser.add_argument(
        "files", nargs="*", type=Path, help="full paths of files to update"
    )
    parser.add_argument(
        "--list",
        type=Path,
        default=None,
        metavar="PATH",
        help="text file with one full file path per line",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_ROOT,
        help=f"watched folder (default: {DEFAULT_ROOT})",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB,
        help=f"SQLite database path (default: {DEFAULT_DB})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show what would change without writing the database",
    )
    args = parser.parse_args(argv)

    root = args.root.expanduser().resolve()
    db_path = args.db.expanduser().resolve()

    if not root.is_dir():
        print(f"Folder not found: {root}", file=sys.stderr)
        return 2

    files = list(args.files)
    if args.list is not None:
        list_path = args.list.expanduser()
        if not list_path.is_file():
            print(f"List file not found: {list_path}", file=sys.stderr)
            return 2
        try:
            files.extend(read_list(list_path))
        except (OSError, UnicodeError) as exc:
            print(f"Could not read the list file: {exc}", file=sys.stderr)
            return 2

    if not files:
        print("No file paths given.", file=sys.stderr)
        return 2

    connection: sqlite3.Connection | None = None
    counts = {"updated": 0, "unchanged": 0, "would-update": 0, "skipped": 0}
    errors = 0
    try:
        if args.dry_run:
            if db_path.is_file():
                connection = sqlite3.connect(
                    f"file:{db_path.as_posix()}?mode=ro", uri=True
                )
                has_table = connection.execute(
                    "SELECT 1 FROM sqlite_master "
                    "WHERE type='table' AND name='files'"
                ).fetchone()
                previous = (
                    dict(connection.execute("SELECT path, modified_ns FROM files"))
                    if has_table
                    else {}
                )
                connection.close()
                connection = None
            else:
                previous = {}
        else:
            connection = open_database(db_path)
            previous = dict(
                connection.execute("SELECT path, modified_ns FROM files")
            )

        pending: list[tuple[str, int]] = []
        for raw_path in files:
            path = raw_path.expanduser()
            try:
                resolved = path.resolve()
                relative = resolved.relative_to(root).as_posix()
            except ValueError:
                counts["skipped"] += 1
                print(f"  {path}: skipped (not inside {root})")
                continue
            if not resolved.is_file():
                counts["skipped"] += 1
                print(f"  {path}: skipped (file not found)")
                continue
            try:
                modified_ns = resolved.stat().st_mtime_ns
            except OSError as exc:
                errors += 1
                print(f"  {path}: FAILED - {exc}", file=sys.stderr)
                continue
            if previous.get(relative) == modified_ns:
                counts["unchanged"] += 1
                print(f"  {path}: {status_label('unchanged')}")
                continue
            status = "would-update" if args.dry_run else "updated"
            counts[status] += 1
            print(f"  {path}: {status_label(status)}")
            pending.append((relative, modified_ns))

        if not args.dry_run and connection is not None:
            with connection:
                connection.executemany(
                    "INSERT INTO files (path, modified_ns) VALUES (?, ?) "
                    "ON CONFLICT(path) DO UPDATE "
                    "SET modified_ns = excluded.modified_ns",
                    pending,
                )
    except sqlite3.Error as exc:
        errors += 1
        print(f"Database error: {exc}", file=sys.stderr)
    finally:
        if connection is not None:
            connection.close()

    changed_label = "would update" if args.dry_run else "changed"
    changed_count = counts["would-update"] if args.dry_run else counts["updated"]
    print(
        f"Done: {changed_count} {changed_label}, {counts['updated']} updated, "
        f"{counts['unchanged']} unchanged, {counts['skipped']} skipped, "
        f"{errors} failed"
    )
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
