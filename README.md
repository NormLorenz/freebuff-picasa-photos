# Freebuff Skills

This README explains:

1. What a Freebuff skill is and how to write one.
2. What the `export-files` skill does.
3. What the `update-caption` skill does.
4. What the `update-database` skill does.
5. How the skills depend on each other, and why `update-database` is needed.
6. How to run a skill by hand.
7. How to run all skills with one prompt.

## 1. What a skill is

A skill is a set of written instructions that the Freebuff agent follows for one
kind of task. A skill changes the agent's instructions for that turn. It does not
add new tools and does not guarantee a result.

Freebuff looks for project skills here:

```text
.agents/skills/<skill-name>/SKILL.md
```

Key facts about skills in Freebuff:

- A skill file is Markdown with front matter: a `name` and a `description`.
  The `description` tells the agent when to use the skill.
- Put extra files (scripts, notes, templates) in the same skill folder. The
  instructions can refer to them with paths relative to the skill folder. This
  README uses `.agents/skills/<name>/scripts/...` paths from the project root.
- Freebuff Desktop reads `.agents/skills` in the open project. The terminal CLI
  reads skills from the project and from `~/.agents/skills` (and the
  Claude-compatible `.claude/skills` and `~/.claude/skills`). A project skill
  wins when names match.
- Account skills live in **Settings → Skills** (Discover, Create, Upload).
  They are offered in every chat and on every device.
- Type `/skills` to list the skills that are loaded.
- A skill is context, not a capability. If the skill needs a script, the agent
  must be able to run that script.

### Skill file format

```markdown
---
name: export-files
description: Create or update the file database for "G:\My Drive\Pictures\Export" and return only files that are new or updated.
---

1. Run the script.
2. Return only the file paths it prints.
```

## 2. The `export-files` skill

This project has three skills. They are described in sections 2 to 4. The first is `export-files`:

```text
.agents/skills/export-files/
  SKILL.md
  scripts/sync_files.py
```

The skill watches this folder and all its subfolders:

```text
G:\My Drive\Pictures\Export
```

`sync_files.py` creates or updates a small SQLite database at
`.agents/skills/export-files/files.db`. The database table has these columns:

- `path`: the file path relative to `G:\My Drive\Pictures\Export`.
- `modified_ns`: the last-modified time of the file in nanoseconds.
- `current_title`: the title read from the photo in the last caption run.
- `previous_title`: the title used for the caption band on the photo.

The first two columns show when a file changed. The title columns are filled
by the `update-caption` skill. The database does not store file size, hashes,
or file contents.

What the skill returns:

- **First run:** the database is empty, so every file is new. The skill returns
  all files in the folder.
- **Later runs:** the skill returns only files that are new or whose
  last-modified time is different from the stored time.
- **No changes:** the skill replies: "No new or updated files."
- **Deleted files:** they are removed from the database and are not returned.

The script only reads file names and metadata. It never changes files in the
watched folder. It needs Python 3 and uses only the standard library.

To run the script directly from the project root:

```powershell
python .agents/skills/export-files/scripts/sync_files.py
```

Optional arguments:

- `--root <folder>` scans a different folder.
- `--db <path>` uses a different database file.
- `--no-update` does not change the database. It reads the stored times
  and reports new or updated files only. You can run it many times and get
  the same list until the database is updated.
- `--output <path>` also writes the list to a text file, one full path per
  line. Another skill can read this file. An empty file means no changes.

## 3. The `update-caption` skill

The second skill is `update-caption`:

```text
.agents/skills/update-caption/
  SKILL.md
  scripts/update_caption.py
```

It sets a caption at the bottom of every JPEG photo in a list file. The list
file has one full path per line. You can make this list with the export-files
skill:

```powershell
python .agents/skills/export-files/scripts/sync_files.py --no-update --output changed.txt
```

Then run the caption script:

```powershell
python .agents/skills/update-caption/scripts/update_caption.py changed.txt
```

To update the caption for one photo only, make a list file with one line.
Write the full photo path in that line:

```powershell
Set-Content -Path one-photo.txt -Value 'G:\My Drive\Pictures\Export\junk\1-image_74565c0b.jpg'
python .agents/skills/update-caption/scripts/update_caption.py one-photo.txt
```

You can also ask the Freebuff agent with a prompt like:

```text
Please update the caption only for the photo located at G:\My Drive\Pictures\Export\junk\1-image_74565c0b.jpg
```

The agent makes a list file with that one path, runs the caption script, and
removes the list file. The photo must be inside the watched folder. Use
`--root` when the photo is in another folder.

The title comes from the photo's Title property: XMP first, then IPTC, then
EXIF `XPTitle`. This is the same property that Windows shows as "Title". You
can also set one title text for all photos with `--caption "Holiday in Rome"`.

The database keeps `current_title` (the title read from the photo) and
`previous_title` (the title used for the caption band on the photo). If the
two titles are different, or the photo has no caption band yet, the script
draws the caption band at the bottom of the photo with the current title. If
the photo already has a band from this script, the script removes the old band
and adds the new one. If the titles match and the band is present, the photo
is not changed. A photo with no title is skipped.

The script marks the band with a private EXIF tag (`0xC7A0`) so a later run
can find it and replace it. The script keeps the other metadata. It needs
Pillow: `python -m pip install Pillow`.

Optional arguments:

- `--dry-run` shows what the script would change and writes nothing.
- `--caption "text"` sets one title text for all photos.
- `--root <folder>` and `--db <path>` select another watched folder or database.
- `--font <path>` sets the caption font.
- `--quality <50-100>` sets the JPEG quality for rewritten files (default: 95).

## 4. The `update-database` skill

The third skill is `update-database`:

```text
.agents/skills/update-database/
  SKILL.md
  scripts/update_database.py
```

It updates the last-modified time stored in the export-files database for a
given file, so the database matches the file again. It does not change the
file. Use it when a file changed in another way and you want the database to
match the file again.

Run it with one or more full file paths:

```powershell
python .agents/skills/update-database/scripts/update_database.py "G:\My Drive\Pictures\Export\junk\image_74565c0b.jpg"
```

You can also give a list file with `--list`, one full path per line:

```powershell
python .agents/skills/update-database/scripts/update_database.py --list changed.txt
```

Each file must be inside the watched folder. If the file has no row in the
database, the script adds one.

Optional arguments:

- `--dry-run` shows what would change and writes nothing.
- `--root <folder>` and `--db <path>` select another watched folder or
  database file.

## 5. Skill dependencies and why `update-database` is needed

All three skills share one database file:
`.agents/skills/export-files/files.db`. Every skill stores the same kind of
row: a path relative to `G:\My Drive\Pictures\Export`, the last-modified time,
and the two title columns (`current_title` and `previous_title`). Each script
creates the table or adds missing title columns if they are not there yet.

**Why `update-database` is needed:** after the caption step, some files in the
list can still have an old stored time, or no row at all.

- `update-caption` stores the new time only for JPEG photos that it changes.
  It skips other files, such as `.picasa.ini`, and JPEG photos with no title.
  Without `update-database`, the next export check lists those files again as
  new or updated.
- `update-caption` leaves a photo unchanged when its title and caption band
  already match. If that photo changed in another way, only
  `update-database` refreshes its stored time.

So `update-database` clears the rest of the list: non-photo files, photos
without a title, and photos that were not rewritten. You can skip it if you
run `export-files` with database update instead, or if you accept that those
files show up again on the next run.

**How the skills depend on each other:**

- `export-files` is the base. It scans the folder and compares file times
  with the database to find new or updated files. It does not read photo
  titles. It also removes rows for deleted files when it updates the database.
  With `--no-update`, it only makes a list and leaves the database alone.
- `update-caption` needs the list file from `export-files --output` or from
  the user. It reads and writes the title columns in the same database. It
  compares each photo's current title with the stored `previous_title` to
  decide if the caption band must be added or replaced. It does not remove
  rows for deleted files, and it does not handle non-JPEG files or photos
  without a title.
- `update-database` needs the same database and the list file or file paths.
  It changes only the stored last-modified time. It keeps the title columns
  as they are. It also adds a row if one is missing.

## 6. Run a skill by hand

**In Freebuff Desktop (or another app that shows project skills):**

1. Open this project folder.
2. Type `/export-files` in the chat and send it.
3. Type `/skills` if the command is not found. Check that the file is at
   `.agents/skills/export-files/SKILL.md`, then reload or reopen the
   client. Skills load when the client starts.

If the skill description matches your request, the agent can also load it on its
own. For example, ask: "Which files in my export folder changed?"

**In the Freebuff CLI:**

```bash
cd <project-folder>
freebuff
```

Then type `/skills` to see the list, then `/export-files`. Some CLI
builds list the command as `/skill:export-files`. The CLI is an
interactive client: it does not take a prompt as a command-line argument.

**Without the agent, run the same work directly:**

```powershell
python .agents/skills/export-files/scripts/sync_files.py
```

## 7. Run the skills with one prompt

You can ask the Freebuff agent to do all three steps in one chat message. Send
this prompt:

```text
Find the new or updated files in my export folder, make a list of them, update
their captions if necessary using the caption already in each photo, and then
update the database with the latest last-modified times.
```

The agent then does these steps:

1. It loads the `export-files` skill and makes a list of new or updated files
   without changing the database:
   `python .agents/skills/export-files/scripts/sync_files.py --no-update --output <list-file>`
2. It loads the `update-caption` skill and checks each photo in the list. If
   the photo's title is different from the previous title stored in the
   database, or the photo has no caption band yet, the script creates or
   replaces the caption band at the bottom of the photo:
   `python .agents/skills/update-caption/scripts/update_caption.py <list-file>`
3. It loads the `update-database` skill and updates the stored last-modified
   time for each file in the list to the file's current time, so the next run
   does not list these files again:
   `python .agents/skills/update-database/scripts/update_database.py --list <list-file>`
4. It reports which photos changed, which photos had no caption, and how many
   database rows were updated. It then removes the list file.

If you want one caption text on all the photos, add it to the prompt:

```text
Find the new or updated files in my export folder, make a list of them, set
their caption to "Holiday in Rome", and then update the database with the
latest last-modified times.
```

The agent then adds `--caption "Holiday in Rome"` to the caption script.

You can also type `/export-files`, `/update-caption`, and `/update-database` in
separate messages. Each skill only does its own step. The agent keeps the list
in the chat, or it can write it to a file with `--output`.

Note: the caption script saves each changed photo again, so the photo gets a
new last-modified time. The caption script also stores this new time in the
database. Step 3 is still useful to refresh the stored time for files that
changed in another way. See section 5 for details.

## 8. Project layout

```text
.agents/skills/export-files/SKILL.md
.agents/skills/export-files/scripts/sync_files.py
.agents/skills/update-caption/SKILL.md
.agents/skills/update-caption/scripts/update_caption.py
.agents/skills/update-database/SKILL.md
.agents/skills/update-database/scripts/update_database.py
README.md
```

The database `.agents/skills/export-files/files.db` is created on the first
run.

TODO:
- Ignore all .picasa.ini files
