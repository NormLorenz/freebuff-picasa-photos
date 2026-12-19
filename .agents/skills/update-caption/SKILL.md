---
name: update-caption
description: Create or update the caption band at the bottom of JPEG photos from a list file, such as the list from the export-files skill. The export-files database stores each photo's current title and previous title; if they are different, the script draws or replaces the caption band with the current title. Use when the user wants to add, set, or update the caption for photos in a list file.
---

# Goal
Set the caption at the bottom of every JPEG photo in a list file. The list comes
from the export-files skill (`--output` option) or from the user. The title
comes from the photo itself (XMP, then IPTC, then EXIF `XPTitle`), or from
`--caption`.

The export-files database (`.agents/skills/export-files/files.db`) keeps two
title columns for each file:

- `current_title`: the title read from the photo in the last run.
- `previous_title`: the title used for the caption band that is on the photo.

If the current title and the previous title are different, or the photo has no
caption band yet, the script adds the caption band with the current title. If
the photo has a band from this script, the script removes the old band first,
so the new band replaces it. If the titles match and the band is present, the
photo is not changed.

# Step-by-Step Instructions
1. **Get the list of photos.**
   - If the user gives a list file, use it.
   - If the user asks to caption the new or updated photos in
     `G:\My Drive\Pictures\Export`, first make a list without changing the
     export-files database:
     `python .agents/skills/export-files/scripts/sync_files.py --no-update --output <list-file>`
2. **Run the bundled script** from the project root:
   `python .agents/skills/update-caption/scripts/update_caption.py <list-file>`
   - The list file has one full path per line. Every photo must be inside the
     watched folder (`G:\My Drive\Pictures\Export` by default).
   - Leave out `--caption` to use the Title already in each photo.
   - Give `--caption "Caption text"` to use one title text for all photos.
   - `--dry-run` shows what the script would change and writes nothing.
   - Optional: `--root <folder>` and `--db <path>` select another watched
     folder or database; `--font <path>` and `--quality <50-100>` select the
     caption font and JPEG quality (default quality: 95).
3. **Check the exit status.** On a non-zero exit, report the exact error text
   from stderr. The script reports failed photos on stderr and goes on with the
   other photos.
4. **Return the result.** Report each photo with its status:
   - `created`: the photo had no caption band and now has one.
   - `updated`: the photo had a different title or band, and now has the new
     caption band.
   - `metadata`: the band was already correct; only the EXIF Title was synced.
   - `unchanged`: the title matches the stored previous title and the band is
     present.
   - `skipped`: the path is not an existing .jpg/.jpeg file, is outside the
     watched folder, or the photo has no title and no `--caption` was given.

# Constraints & Output Format
- **Only change the photos in the list.** Do not scan other folders.
- **Do not change other photo metadata.** Keep EXIF, XMP, IPTC, ICC profile,
  and DPI data. The Title value is set to the current title.
- **The photo pixels change only to add or replace the caption band.** The
  band from this script is marked with a private EXIF tag (`0xC7A0`) in the
  photo, so a later run can find and replace it.
- **The script updates the title columns in the database** (`current_title`
  and `previous_title`) and the stored modified time. It does not change the
  list file.
- **The `--caption` text must not be blank.** If it is empty or only spaces,
  the script stops with an error.
- The script needs Pillow: `python -m pip install Pillow`.
- A failed photo does not stop the run. The script lists all failed photos and
  exits with status 1.
