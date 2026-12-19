#!/usr/bin/env python3
"""Create or update the file database and print only new or updated files.

The SQLite database stores only each file's relative path and last-modified
time (nanoseconds since the Unix epoch). Python standard library only.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import stat
import sys
from pathlib import Path

DEFAULT_ROOT = Path(r"G:\My Drive\Pictures\Export")
DEFAULT_DB = Path(__file__).resolve().parent.parent / "files.db"


class ScanError(Exception):
    """Raised when part of the watched folder cannot be read."""


def scan_files(root: Path) -> dict[str, int]:
    """Return {relative POSIX path: modified_ns} for every regular file."""
    files: dict[str, int] = {}
    errors: list[OSError] = []

    def record_error(exc: OSError) -> None:
        errors.append(exc)

    for dirpath, _dirnames, filenames in os.walk(
        root, onerror=record_error, followlinks=False
    ):
        for name in filenames:
            full_path = Path(dirpath) / name
            try:
                file_stat = full_path.stat(follow_symlinks=False)
            except OSError as exc:
                errors.append(exc)
                continue
            if not stat.S_ISREG(file_stat.st_mode):
                continue
            relative = full_path.relative_to(root).as_posix()
            files[relative] = file_stat.st_mtime_ns

    if errors:
        details = "; ".join(str(exc) for exc in errors[:3])
        if len(errors) > 3:
            details += f"; and {len(errors) - 3} more"
        raise ScanError(details)
    return files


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


def read_previous(connection: sqlite3.Connection) -> dict[str, int]:
    """Return {relative path: modified_ns} from the database."""
    return dict(connection.execute("SELECT path, modified_ns FROM files"))


def find_changes(
    previous: dict[str, int], scanned: dict[str, int]
) -> tuple[list[str], list[str]]:
    """Return (changed, removed) relative paths compared to the database."""
    changed = sorted(
        path
        for path, modified_ns in scanned.items()
        if previous.get(path) != modified_ns
    )
    removed = sorted(previous.keys() - scanned.keys())
    return changed, removed


def apply_changes(
    connection: sqlite3.Connection,
    scanned: dict[str, int],
    changed: list[str],
    removed: list[str],
) -> None:
    """Write changed and removed files to the database."""
    with connection:
        connection.executemany(
            "DELETE FROM files WHERE path = ?", [(path,) for path in removed]
        )
        connection.executemany(
            "INSERT INTO files (path, modified_ns) VALUES (?, ?) "
            "ON CONFLICT(path) DO UPDATE SET modified_ns = excluded.modified_ns",
            [(path, scanned[path]) for path in changed],
        )


def sync_database(
    connection: sqlite3.Connection, scanned: dict[str, int]
) -> list[str]:
    """Store the current scan and return relative paths of new/changed files."""
    previous = read_previous(connection)
    changed, removed = find_changes(previous, scanned)
    apply_changes(connection, scanned, changed, removed)
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Create or update the file database and print only new or updated "
            "files, one full path per line."
        )
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_ROOT,
        help=f"Folder to scan (default: {DEFAULT_ROOT}).",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB,
        help=f"SQLite database path (default: {DEFAULT_DB}).",
    )
    parser.add_argument(
        "--no-update",
        action="store_true",
        help="Do not change the database; only report new or updated files.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        metavar="PATH",
        help="Also write the new or updated file paths to this file, one per line.",
    )
    args = parser.parse_args(argv)

    root = args.root.expanduser().resolve()
    db_path = args.db.expanduser().resolve()

    if not root.is_dir():
        print(f"Folder not found: {root}", file=sys.stderr)
        return 2

    try:
        scanned = scan_files(root)
    except ScanError as exc:
        print(f"Could not read the folder: {exc}", file=sys.stderr)
        return 1

    connection: sqlite3.Connection | None = None
    try:
        if args.no_update:
            if db_path.is_file():
                connection = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
                previous = (
                    read_previous(connection)
                    if connection.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='files'"
                    ).fetchone()
                    else {}
                )
                connection.close()
                connection = None
            else:
                previous = {}
            changed, _removed = find_changes(previous, scanned)
        else:
            connection = open_database(db_path)
            changed = sync_database(connection, scanned)
    except (sqlite3.Error, OSError) as exc:
        print(f"Database error: {exc}", file=sys.stderr)
        return 1
    finally:
        if connection is not None:
            connection.close()

    lines = [str(root.joinpath(*relative.split("/"))) for relative in changed]
    if args.output is not None:
        output_path = args.output.expanduser()
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            text = "".join(f"{line}\n" for line in lines)
            output_path.write_text(text, encoding="utf-8")
        except OSError as exc:
            print(f"Could not write output file: {exc}", file=sys.stderr)
            return 1

    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
