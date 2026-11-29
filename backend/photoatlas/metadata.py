"""Metadata extraction: capture date, GPS, dimensions, camera.

Images use Pillow's EXIF reader (HEIC/HEIF via pillow-heif); videos use the
lightweight box parser in :mod:`mp4meta`. When a file has no capture date we
fall back to a date in the filename, then to the file's modification time.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from .mp4meta import read_video_meta

log = logging.getLogger(__name__)

try:  # HEIC/HEIF support
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HEIF_AVAILABLE = True
except Exception:  # pragma: no cover - optional dependency
    HEIF_AVAILABLE = False

Image.MAX_IMAGE_PIXELS = 400_000_000

IMAGE_EXT = {
    ".jpg", ".jpeg", ".heic", ".heif", ".png", ".tif", ".tiff", ".webp", ".gif", ".bmp",
    ".dng", ".cr2", ".cr3", ".nef", ".arw", ".orf", ".rw2", ".raf", ".srw", ".pef",
}
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".3gp", ".avi", ".mkv", ".mts", ".m2ts", ".wmv"}
BMFF_EXT = {".mov", ".mp4", ".m4v", ".3gp"}
LIVE_VIDEO_EXT = {".mov", ".mp4"}

_FILENAME_DT = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[-_.]?(\d{2})[-_.]?(\d{2})[ _T-]?(\d{2})[-_.:]?(\d{2})[-_.:]?(\d{2})(?:\d{3})?(?!\d)"
)
_FILENAME_D = re.compile(r"(?<!\d)((?:19|20)\d{2})[-_.](\d{2})[-_.](\d{2})(?!\d)")


def kind_for(ext: str) -> str | None:
    ext = ext.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    return None


@dataclass
class Meta:
    taken_at: datetime | None = None  # naive local wall-clock time
    tz_offset: str | None = None
    date_source: str | None = None
    lat: float | None = None
    lon: float | None = None
    alt: float | None = None
    width: int | None = None
    height: int | None = None
    orientation: int | None = None
    duration: float | None = None
    camera: str | None = None


# --- helpers ---------------------------------------------------------------


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return f if math.isfinite(f) else None


def _dms(value, ref) -> float | None:
    try:
        parts = [_num(x) for x in value]
    except TypeError:
        return _num(value)
    if len(parts) != 3 or any(p is None for p in parts):
        return None
    deg = parts[0] + parts[1] / 60 + parts[2] / 3600
    if isinstance(ref, bytes):
        ref = ref.decode("ascii", "ignore")
    if str(ref).strip().upper() in ("S", "W"):
        deg = -deg
    return deg


def _clean(s) -> str | None:
    if s is None:
        return None
    if isinstance(s, bytes):
        s = s.decode("utf-8", "ignore")
    s = str(s).replace("\x00", "").strip()
    return s or None


def _exif_datetime(s) -> datetime | None:
    s = _clean(s)
    if not s:
        return None
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
        return dt if dt.year >= 1900 else None
    return None


def _valid_coords(lat, lon) -> bool:
    return (
        lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180
        and not (abs(lat) < 1e-6 and abs(lon) < 1e-6)
    )


def camera_name(make: str | None, model: str | None) -> str | None:
    make, model = _clean(make), _clean(model)
    if make and model and model.lower().startswith(make.split()[0].lower()):
        return model
    return " ".join(x for x in (make, model) if x) or None


def date_from_filename(name: str) -> datetime | None:
    for rx, n in ((_FILENAME_DT, 6), (_FILENAME_D, 3)):
        m = rx.search(name)
        if not m:
            continue
        try:
            dt = datetime(*(int(g) for g in m.groups()[:n]))
        except ValueError:
            continue
        if 1990 <= dt.year <= datetime.now().year + 1:
            return dt
    return None


def local_from_utc(dt_utc: datetime, tz_name: str = "") -> tuple[datetime, str]:
    if tz_name:
        from zoneinfo import ZoneInfo

        local = dt_utc.astimezone(ZoneInfo(tz_name))
    else:
        local = dt_utc.astimezone()
    off = int(local.utcoffset().total_seconds() // 60)
    sign = "+" if off >= 0 else "-"
    return local.replace(tzinfo=None), f"{sign}{abs(off) // 60:02d}:{abs(off) % 60:02d}"


# --- extractors -------------------------------------------------------------


def _image_meta(path: Path, meta: Meta) -> None:
    with Image.open(path) as im:
        w, h = im.size
        exif = im.getexif()
        orientation = exif.get(0x0112)
        sub = exif.get_ifd(0x8769)
        gps = exif.get_ifd(0x8825)
        dt = _exif_datetime(sub.get(0x9003)) or _exif_datetime(sub.get(0x9004)) or _exif_datetime(
            exif.get(0x0132)
        )
        if dt:
            meta.taken_at, meta.date_source = dt, "exif"
            off = _clean(sub.get(0x9011)) or _clean(sub.get(0x9010))
            if off and re.fullmatch(r"[+-]\d{2}:\d{2}", off):
                meta.tz_offset = off
        if gps:
            lat = _dms(gps.get(2), gps.get(1, "N")) if gps.get(2) is not None else None
            lon = _dms(gps.get(4), gps.get(3, "E")) if gps.get(4) is not None else None
            if _valid_coords(lat, lon):
                meta.lat, meta.lon = round(lat, 7), round(lon, 7)
                alt = _num(gps.get(6))
                if alt is not None:
                    ref = gps.get(5)
                    if ref in (1, b"\x01"):
                        alt = -alt
                    meta.alt = round(alt, 1)
        meta.camera = camera_name(exif.get(0x010F), exif.get(0x0110))
        if isinstance(orientation, int) and 1 <= orientation <= 8:
            meta.orientation = orientation
            if orientation >= 5:
                w, h = h, w
        meta.width, meta.height = w, h


def _video_meta(path: Path, meta: Meta, tz_name: str) -> None:
    with open(path, "rb") as fh:
        vm = read_video_meta(fh)
    if _valid_coords(vm.lat, vm.lon):
        meta.lat, meta.lon, meta.alt = round(vm.lat, 7), round(vm.lon, 7), vm.alt
    meta.duration, meta.width, meta.height = vm.duration, vm.width, vm.height
    meta.camera = camera_name(vm.make, vm.model)
    if vm.created_local:
        meta.taken_at, meta.tz_offset, meta.date_source = vm.created_local, vm.tz_offset, "video"
    elif vm.created_utc and vm.created_utc.year >= 1990:
        try:
            meta.taken_at, meta.tz_offset = local_from_utc(vm.created_utc, tz_name)
        except Exception as exc:  # unknown zone name / missing tz database
            log.warning("Timezone %r unusable (%s); using system local time", tz_name, exc)
            meta.taken_at, meta.tz_offset = local_from_utc(vm.created_utc, "")
        meta.date_source = "video"


def extract(path: Path, kind: str, mtime: float, tz_name: str = "") -> Meta:
    meta = Meta()
    ext = path.suffix.lower()
    try:
        if kind == "image":
            _image_meta(path, meta)
        elif ext in BMFF_EXT:
            _video_meta(path, meta, tz_name)
    except Exception as exc:  # unreadable / unsupported file: keep indexing it
        log.debug("Metadata read failed for %s: %s", path, exc)
    if meta.taken_at is None:
        dt = date_from_filename(path.name)
        if dt:
            meta.taken_at, meta.date_source = dt, "filename"
    if meta.taken_at is None:
        meta.taken_at, meta.date_source = datetime.fromtimestamp(mtime), "mtime"
    meta.taken_at = meta.taken_at.replace(microsecond=0)
    return meta


def wallclock_ts(dt: datetime) -> int:
    """Seconds since epoch reading the naive wall-clock time as UTC (stable sort key)."""
    return int(dt.replace(tzinfo=timezone.utc).timestamp())
