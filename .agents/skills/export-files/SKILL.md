---
name: export-files
description: Create or update the file database for "G:\My Drive\Pictures\Export" and return only files that are new or updated. Use when the user asks which files in that folder changed, to refresh the file database, or to run the picture export check. Can also run read-only without updating the database and write the list to a file for another skill.
---

# Goal
Keep a database of all files in `G:\My Drive\Pictures\Export` (including subfolders) and their last-modified times. Return only the files that are new or whose last-modified time changed since the previous run.

# Step-by-Step Instructions
1. **Run the bundled script** from the project root:
   `python .agents/skills/export-files/scripts/sync_files.py`
   The script scans the folder, updates `.agents/skills/export-files/files.db`,
   and prints the full path of each new or updated file, one per line.

   Optional arguments:
   - `--no-update`: do not change the database. Read the stored times and
     report new or updated files only. Run it again to get the same list
     until the user updates the database.
   - `--output <path>`: also write the list to a text file, one full path per
     line. Another skill can read this file. An empty file means no changes.
2. **Check the exit status.** On a non-zero exit, report the exact error text from
   stderr and stop. Do not change the folder or database by hand.
3. **Return the result.**
   - If stdout is empty, reply exactly: `No new or updated files.`
   - Otherwise, reply with only the file paths printed by the script, one per line.
     Do not add a summary or any other files.

# Constraints & Output Format
- **Only return new or updated files.** Do not list unchanged or deleted files.
- On the first run, every file is new, so the script returns all files.
- Deleted files are removed from the database and are not returned.
- The database stores the relative path and last-modified time, plus the
  `current_title` and `previous_title` columns used by `update-caption`. Do not
  add file size, hash, content, or other fields.
- The watched folder is read-only for this skill: never create, edit, move,
  rename, or delete anything inside it.
- Never edit the database directly; let the script update it.
- Use `--no-update` when the user wants to check for changes without
  changing the database, or when another skill needs the list.
- Use `--output <path>` when another skill needs the list of files.
