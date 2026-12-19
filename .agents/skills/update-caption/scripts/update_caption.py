#!/usr/bin/env python3
"""Create or update the caption band at the bottom of JPEG photos.

The list file has one full photo path per line, for example the output from
export-files (`--output`). For each photo the script reads its Title (XMP,
then IPTC, then EXIF XPTitle), stores it in the export-files database, and
compares it with the previous title stored for that photo. If the titles are
different, or the photo has no caption band yet, the script draws the title in
a band at the bottom of the photo. If the photo already has a band from this
script, the old band is removed before the new one is added.

Python standard library and Pillow are required.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps
except ImportError:  # pragma: no cover - dependency guard
    sys.exit("Pillow is required. Install it with:  python -m pip install Pillow")

# --- EXIF / TIFF tag numbers -------------------------------------------------

XPTITLE_TAG = 0x9C9B  # Windows "Title" property, UTF-16LE bytes
ORIENTATION_TAG = 0x0112
IMAGE_WIDTH_TAG = 0x0100
IMAGE_HEIGHT_TAG = 0x0101
EXIF_IFD_TAG = 0x8769
GPS_IFD_TAG = 0x8825
INTEROP_IFD_TAG = 0xA005
EXIF_PIXEL_X_TAG = 0xA002
EXIF_PIXEL_Y_TAG = 0xA003

# Private tag that marks a photo whose caption band was added by this script.
STAMP_TAG = 0xC7A0
STAMP_PREFIX = b"title-stamp/"
STAMP_VALUE = STAMP_PREFIX + b"1"

# Captions written by other apps can live in XMP or IPTC.
IPTC_RESOURCE = 0x0404
IPTC_OBJECT_NAME = (2, 5)
IPTC_CAPTION = (2, 120)

XMP_RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
XMP_DC = "{http://purl.org/dc/elements/1.1/}"
XMP_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

PHOTOSHOP_HEADER = b"Photoshop 3.0\x00"
MAX_JPEG_SEGMENT = 65533
XMP_OVERHEAD = 29

DEFAULT_ROOT = Path(r"G:\My Drive\Pictures\Export")
DEFAULT_DB = (
    Path(__file__).resolve().parent.parent.parent / "export-files" / "files.db"
)

# --- Look of the caption band ------------------------------------------------

BAND_COLOR = (255, 255, 255)
TEXT_COLOR = (24, 24, 28)

FONT_FILES = (
    "segoeui.ttf",
    "arial.ttf",
    "calibri.ttf",
    "tahoma.ttf",
    "DejaVuSans.ttf",
    "LiberationSans-Regular.ttf",
)


# --- Fonts -------------------------------------------------------------------


def font_search_dirs() -> list[Path]:
    dirs: list[Path] = []
    if os.name == "nt":
        dirs.append(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts")
        user_fonts = Path.home() / "AppData" / "Local" / "Microsoft" / "Windows" / "Fonts"
        dirs.append(user_fonts)
    dirs.extend(
        [
            Path("/usr/share/fonts"),
            Path("/usr/local/share/fonts"),
            Path.home() / ".fonts",
            Path("/System/Library/Fonts"),
            Path("/Library/Fonts"),
        ]
    )
    return [d for d in dirs if d.is_dir()]


def resolve_font(explicit: str | None) -> Path | None:
    """Return a usable TrueType font file, or None for Pillow's built-in font."""
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise SystemExit(f"Font not found: {path}")
        return path

    directories = font_search_dirs()
    for directory in directories:
        for name in FONT_FILES:
            candidate = directory / name
            if candidate.is_file():
                return candidate
    for directory in directories:
        for name in FONT_FILES:
            for candidate in directory.rglob(name):
                if candidate.is_file():
                    return candidate
    return None


@functools.lru_cache(maxsize=256)
def load_font(
    size: int, font_path: str | None
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if font_path:
        return ImageFont.truetype(font_path, size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1 has no size argument
        return ImageFont.load_default()


def text_width(font: ImageFont.FreeTypeFont | ImageFont.ImageFont, text: str) -> float:
    try:
        return font.getlength(text)
    except AttributeError:  # very old Pillow
        return font.getsize(text)[0]


# --- Reading the current caption ---------------------------------------------


def decode_xp_string(raw: object) -> str | None:
    """Decode an XPTitle-style value into the exact text Windows shows."""
    if isinstance(raw, str):
        text = raw
    elif isinstance(raw, (bytes, bytearray)):
        data = bytes(raw).rstrip(b"\x00")
        if not data:
            return None
        try:
            text = data.decode("utf-16-le")
        except UnicodeDecodeError:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = data.decode("latin-1")
        text = text.replace("\x00", "")
    elif isinstance(raw, int) and raw:
        text = chr(raw)
    else:
        return None

    return normalize_title(text)


def normalize_title(text: str | None) -> str | None:
    """Collapse line endings and reject blank values, whatever the source."""
    if not text:
        return None
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return text if text.strip() else None


def exif_title(exif: Image.Exif) -> str | None:
    try:
        raw = exif.get(XPTITLE_TAG)
    except Exception:
        return None
    return decode_xp_string(raw)


def xmp_property_text(root: ElementTree.Element, name: str) -> str | None:
    """Read a dc:* property, preferring the xml:lang="x-default" entry."""
    first: str | None = None
    for prop in root.iter(XMP_DC + name):
        for item in prop.iter(XMP_RDF + "li"):
            text = "".join(item.itertext())
            if not text.strip():
                continue
            if item.get(XMP_LANG) in (None, "x-default"):
                return text
            if first is None:
                first = text
    return first


def xmp_title(xmp: bytes | None) -> str | None:
    """Return dc:title from an XMP packet, falling back to dc:description."""
    if not xmp:
        return None
    if isinstance(xmp, str):
        xmp = xmp.encode("utf-8", "replace")
    try:
        root = ElementTree.fromstring(xmp.strip().rstrip(b"\x00"))
    except (ElementTree.ParseError, ValueError):
        return None
    for name in ("title", "description"):
        text = normalize_title(xmp_property_text(root, name))
        if text:
            return text
    return None


def parse_iptc(block: bytes) -> dict[tuple[int, int], bytes]:
    """Split an IPTC-IIM block into {(record, dataset): raw value}."""
    values: dict[tuple[int, int], bytes] = {}
    pos = 0
    while pos + 5 <= len(block):
        if block[pos] != 0x1C:
            pos += 1
            continue
        record, dataset = block[pos + 1], block[pos + 2]
        length = int.from_bytes(block[pos + 3:pos + 5], "big")
        pos += 5
        if length & 0x8000:
            count = length & 0x7FFF
            length = int.from_bytes(block[pos:pos + count], "big")
            pos += count
        values[(record, dataset)] = block[pos:pos + length]
        pos += length
    return values


def decode_iptc_text(raw: bytes | None) -> str | None:
    if not raw:
        return None
    for encoding in ("utf-8", "cp1252", "latin-1"):
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        text = normalize_title(text)
        if text:
            return text
    return None


def iptc_title(photoshop: dict[int, object] | None) -> str | None:
    """Read ObjectName (2:05) or Caption/Abstract (2:120) from the IPTC block."""
    if not photoshop:
        return None
    block = photoshop.get(IPTC_RESOURCE)
    if isinstance(block, dict):
        block = block.get("data")
    if not isinstance(block, (bytes, bytearray)):
        return None
    values = parse_iptc(bytes(block))
    for key in (IPTC_OBJECT_NAME, IPTC_CAPTION):
        text = decode_iptc_text(values.get(key))
        if text:
            return text
    return None


def read_title(
    exif: Image.Exif,
    xmp: bytes | None = None,
    photoshop: dict[int, object] | None = None,
) -> str | None:
    """Find the photo's Title: XMP, then IPTC, then EXIF XPTitle.

    XMP and IPTC come first because apps such as Windows Explorer store the
    Title there. EXIF XPTitle can hold a value from an earlier caption run.
    """
    for text in (xmp_title(xmp), iptc_title(photoshop), exif_title(exif)):
        if text:
            return text
    return None


def encode_xp_string(text: str) -> bytes:
    """Encode text the same way Windows stores the XPTitle property."""
    return text.encode("utf-16-le") + b"\x00\x00"


def already_stamped(exif: Image.Exif) -> bool:
    try:
        value = exif.get(STAMP_TAG)
    except Exception:
        return False
    if isinstance(value, str):
        return value.startswith("title-stamp/")
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).startswith(STAMP_PREFIX)
    return False


# --- Caption band layout -----------------------------------------------------


def line_metrics(
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont, size: int
) -> tuple[int, int]:
    ascent, descent = font.getmetrics()
    line_height = ascent + descent
    spacing = max(2, round(size * 0.18))
    return line_height, spacing


def wrap_text(
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: float,
) -> list[str]:
    """Greedy wrap that keeps the original characters, breaking at spaces."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for char in paragraph:
            if not current:
                current = char
                continue
            candidate = current + char
            if text_width(font, candidate) <= max_width:
                current = candidate
                continue
            cut = current.rfind(" ")
            if cut > 0:
                lines.append(current[:cut])
                current = current[cut + 1:] + char
            else:
                lines.append(current)
                current = char
        lines.append(current)

    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines or [""]


def caption_font_size(width: int) -> int:
    """The one font size used for every caption, whatever the title length."""
    return max(12, round(width * 0.026))


def layout_caption(
    text: str, size: tuple[int, int], font_path: str | None
) -> dict[str, object]:
    width, height = size
    pad_x = max(14, round(width * 0.05))
    pad_y = max(10, round(height * 0.02))
    max_text_width = max(1, width - 2 * pad_x)
    font_size = caption_font_size(width)

    font = load_font(font_size, font_path)
    lines = wrap_text(text, font, max_text_width)
    line_height, spacing = line_metrics(font, font_size)
    block_height = len(lines) * line_height + (len(lines) - 1) * spacing
    return {
        "font": font,
        "lines": lines,
        "line_height": line_height,
        "spacing": spacing,
        "block_height": block_height,
        "pad_y": pad_y,
    }


def compose_caption(img: Image.Image, layout: dict[str, object]) -> Image.Image:
    width, height = img.size
    band_height = int(layout["block_height"]) + 2 * int(layout["pad_y"])
    canvas = Image.new("RGB", (width, height + band_height), BAND_COLOR)
    canvas.paste(img, (0, 0))

    draw = ImageDraw.Draw(canvas)
    top = height + int(layout["pad_y"])
    step = int(layout["line_height"]) + int(layout["spacing"])
    font = layout["font"]
    for index, line in enumerate(layout["lines"]):
        if line:
            draw.text(
                (width / 2, top + index * step + int(layout["line_height"]) / 2),
                line,
                font=font,
                fill=TEXT_COLOR,
                anchor="mm",
            )
    return canvas


def band_height(
    title: str, width: int, original_height: int, font_path: str | None
) -> int:
    layout = layout_caption(title, (width, original_height), font_path)
    return int(layout["block_height"]) + 2 * int(layout["pad_y"])


def height_without_old_band(
    current_height: int, title: str, width: int, font_path: str | None
) -> int:
    """Find the image height before the old band was added.

    The band padding depends on the original height, so solve for the height
    that makes current_height = original_height + band_height(original_height).
    """
    height = current_height
    for _ in range(8):
        new_height = current_height - band_height(title, width, height, font_path)
        if new_height == height:
            return height
        height = new_height
    return height


def update_exif(
    exif: Image.Exif,
    exif_ifd: dict[int, object],
    size: tuple[int, int],
) -> Image.Exif:
    width, height = size
    exif[STAMP_TAG] = STAMP_VALUE
    exif[ORIENTATION_TAG] = 1  # pixels are now upright
    if IMAGE_WIDTH_TAG in exif:
        exif[IMAGE_WIDTH_TAG] = width
    if IMAGE_HEIGHT_TAG in exif:
        exif[IMAGE_HEIGHT_TAG] = height
    if exif_ifd:
        if EXIF_PIXEL_X_TAG in exif_ifd:
            exif_ifd[EXIF_PIXEL_X_TAG] = width
        if EXIF_PIXEL_Y_TAG in exif_ifd:
            exif_ifd[EXIF_PIXEL_Y_TAG] = height
    return exif


# --- File I/O ----------------------------------------------------------------


def photoshop_app13(photoshop: dict[int, object] | None) -> bytes:
    """Rebuild the APP13 marker so IPTC and the other IRB blocks survive."""
    if not photoshop:
        return b""
    blocks = b""
    for resource_id, value in photoshop.items():
        data = value.get("data") if isinstance(value, dict) else value
        if not isinstance(data, (bytes, bytearray)) or not data:
            continue
        blocks += b"8BIM" + int(resource_id).to_bytes(2, "big") + b"\x00\x00"
        blocks += len(data).to_bytes(4, "big") + bytes(data)
        if len(data) % 2:
            blocks += b"\x00"
    segment_length = 2 + len(PHOTOSHOP_HEADER) + len(blocks)
    if not blocks or segment_length > MAX_JPEG_SEGMENT:
        return b""
    return b"\xff\xed" + segment_length.to_bytes(2, "big") + PHOTOSHOP_HEADER + blocks


def write_jpeg(
    img: Image.Image,
    path: Path,
    exif_bytes: bytes,
    icc_profile: bytes | None,
    dpi: tuple[float, float] | None,
    quality: int,
    xmp: bytes | None = None,
    photoshop: dict[int, object] | None = None,
) -> None:
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.stem}-", suffix=".jpg"
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        params: dict[str, object] = {
            "format": "JPEG",
            "quality": quality,
            "exif": exif_bytes,
        }
        if icc_profile:
            params["icc_profile"] = icc_profile
        if dpi and dpi[0] and dpi[1]:
            params["dpi"] = dpi
        if xmp and len(xmp) <= MAX_JPEG_SEGMENT - XMP_OVERHEAD:
            params["xmp"] = xmp
        extra = photoshop_app13(photoshop)
        if extra:
            params["extra"] = extra
        img.save(tmp_path, **params)
        os.replace(tmp_path, path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise


def process_file(
    path: Path,
    caption: str | None,
    previous_title: str | None,
    *,
    dry_run: bool,
    quality: int,
    font_path: str | None,
) -> tuple[str, str | None]:
    """Return (status, title).

    status is created/updated/unchanged/no-title/dry-run-create/
    dry-run-update/dry-run-metadata.
    When caption is None, the photo's existing Title is used.
    """
    with Image.open(path) as src:
        src.load()
        exif = src.getexif()
        meta_title = read_title(
            exif, src.info.get("xmp"), src.info.get("photoshop")
        )
        title = caption if caption is not None else meta_title
        if title is None:
            return "no-title", None

        stamped = already_stamped(exif)
        need_band = (not stamped) or (previous_title != title)
        need_meta = exif_title(exif) != title
        if not need_band and not need_meta:
            return "unchanged", title
        if dry_run:
            if not need_band:
                return "dry-run-metadata", title
            if not stamped:
                return "dry-run-create", title
            return "dry-run-update", title

        icc_profile = src.info.get("icc_profile")
        dpi = src.info.get("dpi")
        xmp = src.info.get("xmp")
        photoshop = src.info.get("photoshop")

        # Pull every nested IFD into memory before the file handle closes.
        exif_ifd: dict[int, object] = {}
        for tag in (EXIF_IFD_TAG, GPS_IFD_TAG):
            if tag in exif:
                with contextlib.suppress(Exception):
                    nested = exif.get_ifd(tag)
                    if tag == EXIF_IFD_TAG:
                        exif_ifd = nested
        interop = exif_ifd.get(INTEROP_IFD_TAG)
        if interop is not None and not isinstance(interop, dict):
            with contextlib.suppress(Exception):
                exif.get_ifd(INTEROP_IFD_TAG)

        if need_band:
            img = ImageOps.exif_transpose(src).convert("RGB")
            body = img
            if stamped and previous_title:
                width, current_height = img.size
                original_height = height_without_old_band(
                    current_height, previous_title, width, font_path
                )
                if 0 < original_height < current_height:
                    body = img.crop((0, 0, width, original_height))
            layout = layout_caption(title, body.size, font_path)
            canvas = compose_caption(body, layout)
            update_exif(exif, exif_ifd, canvas.size)
        else:
            canvas = src.copy()

        exif[XPTITLE_TAG] = encode_xp_string(title)
        exif_bytes = exif.tobytes()

    write_jpeg(
        canvas,
        path,
        exif_bytes,
        icc_profile,
        dpi,
        quality,
        xmp=xmp,
        photoshop=photoshop,
    )
    if need_band:
        return ("created" if not stamped else "updated"), title
    return "metadata", title


# --- Database ----------------------------------------------------------------


def open_database(db_path: Path) -> sqlite3.Connection:
    """Open the database and add the title columns if they are missing."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS files ("
        "path TEXT PRIMARY KEY, "
        "modified_ns INTEGER NOT NULL, "
        "current_title TEXT, "
        "previous_title TEXT)"
    )
    columns = {
        row[1] for row in connection.execute("PRAGMA table_info(files)")
    }
    if "current_title" not in columns:
        connection.execute("ALTER TABLE files ADD COLUMN current_title TEXT")
    if "previous_title" not in columns:
        connection.execute("ALTER TABLE files ADD COLUMN previous_title TEXT")
    connection.commit()
    return connection


def read_previous_titles(db_path: Path) -> dict[str, str | None]:
    """Return {relative path: previous_title} for a dry run (read only)."""
    if not db_path.is_file():
        return {}
    connection = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        has_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='files'"
        ).fetchone()
        if not has_table:
            return {}
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(files)")
        }
        if "previous_title" not in columns:
            return {}
        return dict(connection.execute("SELECT path, previous_title FROM files"))
    except sqlite3.Error:
        return {}
    finally:
        connection.close()


# --- CLI ---------------------------------------------------------------------


STATUS_LABELS = {
    "created": "created caption",
    "updated": "updated caption",
    "metadata": "updated Title metadata",
    "unchanged": "unchanged",
    "no-title": "skipped (no title in photo)",
    "dry-run-create": "would create caption",
    "dry-run-update": "would update caption",
    "dry-run-metadata": "would update Title metadata",
}


def read_photo_list(list_path: Path) -> list[Path]:
    """Read photo paths from a text file, one path per line."""
    paths: list[Path] = []
    text = list_path.read_text(encoding="utf-8-sig")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        paths.append(Path(line).expanduser())
    return paths


def display_caption(text: str) -> str:
    preview = " ".join(text.split())
    if len(preview) > 48:
        preview = preview[:47] + "…"
    return f'"{preview}"'


def main(argv: list[str] | None = None) -> int:
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")

    parser = argparse.ArgumentParser(
        description=(
            "Create or update the caption band at the bottom of the JPEG "
            "photos listed in a text file, one full path per line. The title "
            "is compared with the previous title stored in the database."
        )
    )
    parser.add_argument(
        "list_file", type=Path, help="text file with one photo path per line"
    )
    parser.add_argument(
        "--caption",
        default=None,
        help=(
            "title text to use for every photo (default: use the Title "
            "already in each photo)"
        ),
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
        help="show what would change without writing anything",
    )
    parser.add_argument(
        "--font",
        metavar="PATH",
        default=None,
        help="TrueType font file to use (default: Segoe UI / Arial / DejaVu Sans)",
    )
    parser.add_argument(
        "--quality",
        type=int,
        default=95,
        choices=range(50, 101),
        metavar="50-100",
        help="JPEG quality for rewritten files (default: 95)",
    )
    args = parser.parse_args(argv)

    caption: str | None = None
    if args.caption is not None:
        caption = normalize_title(args.caption)
        if caption is None:
            print("The caption must not be blank.", file=sys.stderr)
            return 2

    list_path: Path = args.list_file.expanduser()
    if not list_path.is_file():
        print(f"List file not found: {list_path}", file=sys.stderr)
        return 2

    root = args.root.expanduser().resolve()
    if not root.is_dir():
        print(f"Folder not found: {root}", file=sys.stderr)
        return 2
    db_path = args.db.expanduser().resolve()
    font_path = resolve_font(args.font)
    if font_path is None:
        print(
            "warning: no TrueType font found, using Pillow's built-in font",
            file=sys.stderr,
        )
    font_arg = str(font_path) if font_path else None

    try:
        photos = read_photo_list(list_path)
    except (OSError, UnicodeError) as exc:
        print(f"Could not read the list file: {exc}", file=sys.stderr)
        return 2

    if not photos:
        print("No photo paths in the list file.")
        return 0

    print(f"Found {len(photos)} path(s) in {list_path}")

    if args.dry_run:
        previous_titles = read_previous_titles(db_path)
        connection: sqlite3.Connection | None = None
    else:
        try:
            connection = open_database(db_path)
            previous_titles = dict(
                connection.execute("SELECT path, previous_title FROM files")
            )
        except (sqlite3.Error, OSError) as exc:
            print(f"Database error: {exc}", file=sys.stderr)
            return 1

    counts = {
        "created": 0,
        "updated": 0,
        "metadata": 0,
        "unchanged": 0,
        "no-title": 0,
        "dry-run-create": 0,
        "dry-run-update": 0,
        "dry-run-metadata": 0,
        "skipped": 0,
        "failed": 0,
    }
    db_rows: list[tuple[int, str, str, str]] = []

    try:
        for path in photos:
            if path.suffix.lower() not in {".jpg", ".jpeg"}:
                counts["skipped"] += 1
                print(f"  {path}: skipped (not a JPEG file)")
                continue
            if not path.is_file():
                counts["skipped"] += 1
                print(f"  {path}: skipped (file not found)")
                continue
            try:
                relative = path.resolve().relative_to(root).as_posix()
            except ValueError:
                counts["skipped"] += 1
                print(f"  {path}: skipped (not inside {root})")
                continue
            previous_title = previous_titles.get(relative)
            try:
                status, title = process_file(
                    path,
                    caption,
                    previous_title,
                    dry_run=args.dry_run,
                    quality=args.quality,
                    font_path=font_arg,
                )
            except Exception as exc:  # keep going: one bad photo must not stop the run
                counts["failed"] += 1
                print(f"  {path}: FAILED - {type(exc).__name__}: {exc}", file=sys.stderr)
                continue

            counts[status] += 1
            label = STATUS_LABELS[status]
            if title and status not in {"no-title"}:
                label += f": {display_caption(title)}"
                if previous_title and previous_title != title:
                    label += f" (was {display_caption(previous_title)})"
            print(f"  {path}: {label}")

            if args.dry_run or title is None:
                continue
            modified_ns = path.stat().st_mtime_ns
            db_rows.append((modified_ns, relative, title, title))
    finally:
        if connection is not None:
            try:
                if db_rows:
                    with connection:
                        connection.executemany(
                            "INSERT INTO files "
                            "(path, modified_ns, current_title, previous_title) "
                            "VALUES (?, ?, ?, ?) "
                            "ON CONFLICT(path) DO UPDATE SET "
                            "modified_ns = excluded.modified_ns, "
                            "current_title = excluded.current_title, "
                            "previous_title = excluded.previous_title",
                            [(rel, mtime, cur, prev) for mtime, rel, cur, prev in db_rows],
                        )
            except sqlite3.Error as exc:
                counts["failed"] += 1
                print(f"Database error: {exc}", file=sys.stderr)
            connection.close()

    if args.dry_run:
        changed_label = "would change"
        changed_count = (
            counts["dry-run-create"]
            + counts["dry-run-update"]
            + counts["dry-run-metadata"]
        )
    else:
        changed_label = "changed"
        changed_count = (
            counts["created"] + counts["updated"] + counts["metadata"]
        )
    print(
        f"Done: {changed_count} {changed_label}, {counts['created']} created, "
        f"{counts['updated']} updated, {counts['metadata']} metadata only, "
        f"{counts['unchanged']} unchanged, {counts['no-title']} without title, "
        f"{counts['skipped']} skipped, {counts['failed']} failed"
    )
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
