---
name: update-database
description: Update the stored last-modified time in the export-files database for a given file (or files), so the file is not returned again as new or updated. Use when the user wants to mark files as seen in the database after another skill changed them, or to refresh the stored time for given files.
---

# Goal
Update the export-files database so the stored last-modified time of a given
file matches the file's current last-modified time. The file itself is not
changed.

The database is `.agents/skills/export-files/files.db`. Each file is stored as
a path relative to `G:\My Drive\Pictures\Export` and a last-modified time in
nanoseconds.

# Step-by-Step Instructions
1. **Run the bundled script** from the project root:
   `python .agents/skills/update-database/scripts/update_database.py <file> [<file> ...]`
   - Give one or more full file paths.
   - You can also give a list file with `--list <path>`, one full path per line,
     for example the output from export-files (`--output`).
   - Each file must be inside the watched folder.
2. **Check the exit status.** On a non-zero exit, report the exact error text
   from stderr and stop. Do not edit the database by hand.
3. **Return the result.** Report each file with its status:
   - `updated`: the stored time is now the file's current modified time.
   - `unchanged`: the stored time was already the file's current modified time.
   - `skipped`: the path does not exist or is not inside the watched folder.

# Constraints & Output Format
- **Change only the database.** Do not change, move, or delete any file in the
  watched folder.
- **Change only the stored modified time.** Do not change the title columns
  (`current_title`, `previous_title`) or add other columns or values.
- If a file has no row in the database, the script adds one.
- Optional arguments:
  - `--list <path>`: read full file paths from this text file.
  - `--dry-run`: show what would change and do not write the database.
  - `--root <folder>`: watched folder (default: `G:\My Drive\Pictures\Export`).
  - `--db <path>`: database file
    (default: `.agents/skills/export-files/files.db`).
- The script needs Python 3 and uses only the standard library.
