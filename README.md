# add_titles.py

Please create a ready-to-run python program that can traverse a folder/file structure containing jpg photos located in a data folder. Modify each photo adding the text if available from the photo property ‘Title’ and add it to the bottom of each photo. Use a Python library like Pillow to extract the exact string stored in the image's Windows ‘Title’ property (XPTitle in EXIF data) and use Python library like Pillow to expand the bottom canvas of the edited image and stamp the exact ‘Title’ text cleanly underneath. Skip this process if the ‘Title’ property is missing. Wrap the text if necessary but maintain the same font size. Keep a database or stamp the jpg file with a special property indicating it’s been already converted so we can determine if the bottom canvas already exists.

Stamps the Windows **Title** photo property onto JPEG images as a caption band
underneath the picture.

Windows stores that property inside the file as the EXIF tag `XPTitle`
(0x9C9B, UTF‑16LE) — the same text Explorer shows in *Properties → Details →
Title*. For every JPEG under a folder, the script reads that exact string,
extends the bottom of the photo with a white band, and draws the title there,
centered and wrapped. Photos with no title are left untouched.

## What it does

- Recursively finds `.jpg` / `.jpeg` files (any letter case) in the given folder.
- Reads the `XPTitle` tag with Pillow and decodes it as UTF‑16LE, the same
  encoding Windows uses, so accents, CJK and emoji survive intact.
- If `XPTitle` is absent — as with photos written by Picasa, Lightroom or other
  editors — the title is taken from XMP (`dc:title`, then `dc:description`) and
  finally from IPTC (`ObjectName`, then `Caption/Abstract`).
- Skips the file if none of those is present, or the value is empty/whitespace.
- Grows the canvas downwards (the original pixels are not resized or cropped)
  and centers the title in a white band with near‑black text.
- Keeps ICC color profile, DPI, EXIF, XMP and IPTC metadata, and accounts for
  EXIF orientation (the saved image is physically upright, so orientation is
  reset to `1`).
- Marks processed files with a private EXIF tag (`0xC7A0` = `title-stamp/1`), so
  running the script again skips them. No separate database file is needed.
- Edits files **in place**, writing to a temporary file in the same folder and
  then atomically replacing the original. One unreadable photo does not stop the
  rest of the run.

## Requirements

- Python 3.9 or newer
- [Pillow](https://pypi.org/project/Pillow/)

## How to run it

1. Put your photos in a folder named `data` next to the script (subfolders are
   fine):

   ```
   project/
   ├── add_titles.py
   └── data/
       ├── photo1.jpg
       └── trip/
           └── photo2.JPG
   ```

2. Install Pillow, if you do not already have it:

   ```bash
   python -m pip install Pillow
   ```

3. Preview what would happen, without writing anything:

   ```bash
   python add_titles.py --dry-run
   ```

4. Run it for real:

   ```bash
   python add_titles.py
   ```

Output looks like this:

```
Found 2 JPEG file(s) in data
  data/photo1.jpg: stamped: "Sunset over the bay"
  data/trip/photo2.JPG: skipped (no Title property)
Done: 1 stamped, 0 already stamped, 1 without Title, 0 failed
```

To caption a different folder, pass it as the first argument:

```bash
python add_titles.py "D:/Photos/Holiday"
```

Quote the path when it contains spaces (`"G:/My Drive/Pictures/2024-03-09"`).
Without quotes the shell splits it into several arguments; the script rejoins
those when they form an existing folder, otherwise it reports the folder as
not found and reminds you to quote the path. Forward slashes work on Windows.

## Options

| Option | Meaning |
| --- | --- |
| `data` | Folder to process (default: `data`). Must be a folder, not a single file. |
| `--dry-run` | Report what would happen; writes nothing. |
| `--force` | Re-stamp files already marked as done. Warning: this adds *another* caption band below the existing one. |
| `--font PATH` | Use a specific `.ttf` / `.ttc` font file instead of the automatic choice. |
| `--quality 50-100` | JPEG quality when rewriting (default `95`). |
| `-h`, `--help` | Show the built-in help. |

The script exits with status `1` if any file failed, `0` otherwise.

## Notes and limitations

- **Back up your photos first.** Originals are overwritten and there is no undo
  (apart from `--force`, which appends rather than reverts).
- JPEG is re-encoded, so a small amount of quality loss is unavoidable; raise
  `--quality` if that matters to you.
- Fonts are searched in this order: Segoe UI, Arial, Calibri, Tahoma, DejaVu
  Sans, Liberation Sans. If none is installed, Pillow's built-in bitmap font is
  used and a warning is printed.
- A title containing characters that the chosen font lacks (for example
  emoji + Japanese in one title) may show as empty boxes. Pick a font that
  covers those characters with `--font`.
- The title is looked up in EXIF `XPTitle` first, then XMP, then IPTC. A title
  that lives only in a sidecar file (`photo.xmp`) is not picked up.
- Re-running `--force` on an already stamped file stacks captions; the marker is
  the only thing that prevents this.
