#!/usr/bin/env python3
"""
Stamp the Windows "Title" photo property (EXIF XPTitle) onto JPEG images.

For every .jpg/.jpeg file under the data folder (recursively):
  * read the exact string stored in the XPTitle tag (40091, UTF-16LE)
  * if the property is missing or blank, leave the file untouched
  * otherwise extend the bottom of the photo with a caption band and draw the
    title there, picking the largest font size that fits the amount of text
  * write a private EXIF tag so later runs know the caption was already added

Usage:
    python add_titles.py                  # process ./data in place
    python add_titles.py "D:/Photos"      # process another folder
    python add_titles.py --dry-run        # report only, change nothing
    python add_titles.py --force          # re-stamp even marked files

Requires Pillow:  python -m pip install Pillow
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import os
import sys
import tempfile
from pathlib import Path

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

# Private tag 0xC7A0 is unused by the EXIF/TIFF specs, so it is safe to use as
# the "this photo already has its caption" marker. Storing it inside the file
# keeps the state with the photo even if it is moved or renamed.
STAMP_TAG = 0xC7A0
STAMP_PREFIX = b"title-stamp/"
STAMP_VALUE = STAMP_PREFIX + b"1"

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
    # Fonts on Linux live in per-family sub-folders.
    for directory in directories:
        for name in FONT_FILES:
            for candidate in directory.rglob(name):
                if candidate.is_file():
                    return candidate
    return None


@functools.lru_cache(maxsize=256)
def load_font(size: int, font_path: str | None) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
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


# --- Reading the Windows Title property --------------------------------------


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

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text if text.strip() else None


def read_title(exif: Image.Exif) -> str | None:
    try:
        raw = exif.get(XPTITLE_TAG)
    except Exception:
        return None
    return decode_xp_string(raw)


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


# --- Text layout -------------------------------------------------------------


def line_metrics(font: ImageFont.FreeTypeFont | ImageFont.ImageFont, size: int) -> tuple[int, int]:
    ascent, descent = font.getmetrics()
    line_height = ascent + descent
    spacing = max(2, round(size * 0.18))
    return line_height, spacing


def wrap_text(text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, max_width: float) -> list[str]:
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


def ellipsize(line: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, max_width: float) -> str:
    suffix = "…"
    while line and text_width(font, line + suffix) > max_width:
        line = line[:-1]
    return (line.rstrip() + suffix) if line else suffix


def fit_caption(
    text: str,
    font_path: str | None,
    max_width: float,
    max_height: float,
    max_size: int,
    min_size: int,
) -> tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, list[str], int, int, int]:
    """Pick the largest font size whose wrapped text fits the band."""
    for size in range(max_size, min_size - 1, -1):
        font = load_font(size, font_path)
        lines = wrap_text(text, font, max_width)
        line_height, spacing = line_metrics(font, size)
        total = len(lines) * line_height + (len(lines) - 1) * spacing
        if total <= max_height:
            return font, lines, size, line_height, spacing

    # Even the smallest size is too tall: trim and add an ellipsis.
    font = load_font(min_size, font_path)
    lines = wrap_text(text, font, max_width)
    line_height, spacing = line_metrics(font, min_size)
    max_lines = max(1, int((max_height + spacing) // (line_height + spacing)))
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = ellipsize(lines[-1], font, max_width)
    return font, lines, min_size, line_height, spacing


def layout_caption(text: str, size: tuple[int, int], font_path: str | None) -> dict[str, object]:
    width, height = size
    pad_x = max(14, round(width * 0.05))
    pad_y = max(10, round(height * 0.02))
    max_text_width = max(1, width - 2 * pad_x)
    max_text_height = max(1, round(height * 0.35))
    max_size = max(12, round(width * 0.045))
    min_size = min(max(9, round(width * 0.011)), max_size)

    font, lines, _size, line_height, spacing = fit_caption(
        text, font_path, max_text_width, max_text_height, max_size, min_size
    )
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


# --- EXIF bookkeeping --------------------------------------------------------


def update_exif(exif: Image.Exif, exif_ifd: dict[int, object], size: tuple[int, int]) -> Image.Exif:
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


def find_jpegs(root: Path) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg"}
    )


def write_jpeg(
    img: Image.Image,
    path: Path,
    exif_bytes: bytes,
    icc_profile: bytes | None,
    dpi: tuple[float, float] | None,
    quality: int,
) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.stem}-", suffix=".jpg")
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
        img.save(tmp_path, **params)
        os.replace(tmp_path, path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise


def process_file(path: Path, *, force: bool, dry_run: bool, quality: int, font_path: str | None) -> tuple[str, str | None]:
    """Return (status, title) where status is stamped/already/no-title/dry-run."""
    with Image.open(path) as src:
        src.load()
        exif = src.getexif()

        if not force and already_stamped(exif):
            return "already", None

        title = read_title(exif)
        if title is None:
            return "no-title", None
        if dry_run:
            return "dry-run", title

        icc_profile = src.info.get("icc_profile")
        dpi = src.info.get("dpi")
        img = ImageOps.exif_transpose(src).convert("RGB")

        # Pull every nested IFD into memory before the file handle closes;
        # Exif.tobytes() needs them and cannot seek on a closed file.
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

        layout = layout_caption(title, img.size, font_path)
        canvas = compose_caption(img, layout)
        update_exif(exif, exif_ifd, canvas.size)
        exif_bytes = exif.tobytes()

    write_jpeg(canvas, path, exif_bytes, icc_profile, dpi, quality)  # type: ignore[arg-type]
    return "stamped", title


# --- CLI ---------------------------------------------------------------------


STATUS_LABELS = {
    "stamped": "stamped",
    "already": "skipped (already stamped)",
    "no-title": "skipped (no Title property)",
    "dry-run": "would stamp",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Add each JPEG's Windows 'Title' property as a caption under the photo.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Files are modified in place. A private EXIF tag marks processed\n"
            "photos, so running the script again skips them."
        ),
    )
    parser.add_argument(
        "data",
        nargs="?",
        default="data",
        help="folder containing the photos (default: data)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="re-stamp files that are already marked (adds another caption band)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show what would happen without writing anything",
    )
    parser.add_argument(
        "--font",
        metavar="PATH",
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
    return parser


def display_path(path: Path) -> str:
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


def main(argv: list[str] | None = None) -> int:
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")

    args = build_parser().parse_args(argv)
    root = Path(args.data).expanduser()
    if not root.is_dir():
        sys.exit(f"Data folder not found: {root}")

    font_path = resolve_font(args.font)
    if font_path is None:
        print("warning: no TrueType font found, using Pillow's built-in font", file=sys.stderr)

    files = find_jpegs(root)
    if not files:
        print(f"No .jpg/.jpeg files found in {root}")
        return 0

    print(f"Found {len(files)} JPEG file(s) in {root}")
    counts = {"stamped": 0, "already": 0, "no-title": 0, "dry-run": 0, "failed": 0}

    for path in files:
        try:
            status, title = process_file(
                path,
                force=args.force,
                dry_run=args.dry_run,
                quality=args.quality,
                font_path=str(font_path) if font_path else None,
            )
        except Exception as exc:  # keep going: one bad photo must not stop the run
            counts["failed"] += 1
            print(f"  {display_path(path)}: FAILED - {type(exc).__name__}: {exc}", file=sys.stderr)
            continue

        counts[status] += 1
        label = STATUS_LABELS[status]
        if title and status in {"stamped", "dry-run"}:
            preview = " ".join(title.split())
            if len(preview) > 48:
                preview = preview[:47] + "…"
            label += f': "{preview}"'
        print(f"  {display_path(path)}: {label}")

    stamped_label = "would stamp" if args.dry_run else "stamped"
    stamped_count = counts["dry-run"] if args.dry_run else counts["stamped"]
    print(
        f"Done: {stamped_count} {stamped_label}, {counts['already']} already stamped, "
        f"{counts['no-title']} without Title, {counts['failed']} failed"
    )
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
