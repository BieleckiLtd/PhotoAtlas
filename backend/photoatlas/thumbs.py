"""Thumbnails: reuse Synology's ``@eaDir`` thumbnails, generate only as a fallback.

Synology Photos stores ``<dir>/@eaDir/<file>/SYNOPHOTO_THUMB_{SM,M,XL}.jpg``
(and ``SYNOPHOTO_FILM_*.mp4`` web-playable previews for videos). Serving those
costs nothing. For files Synology has not processed (or a dev machine), a
JPEG is generated once into the package's own cache directory.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from . import metadata  # noqa: F401  (registers the HEIF opener)

log = logging.getLogger(__name__)

SIZES: dict[str, tuple[tuple[str, ...], int]] = {
    "sm": (("SYNOPHOTO_THUMB_SM.jpg", "SYNOPHOTO_THUMB_S.jpg", "SYNOPHOTO_THUMB_M.jpg"), 320),
    "m": (("SYNOPHOTO_THUMB_M.jpg", "SYNOPHOTO_THUMB_B.jpg", "SYNOPHOTO_THUMB_XL.jpg"), 640),
    "xl": (
        ("SYNOPHOTO_THUMB_XL.jpg", "SYNOPHOTO_THUMB_L.jpg", "SYNOPHOTO_THUMB_B.jpg", "SYNOPHOTO_THUMB_M.jpg"),
        1600,
    ),
}
FILM_NAMES = ("SYNOPHOTO_FILM_H.mp4", "SYNOPHOTO_FILM_M.mp4", "SYNOPHOTO_FILM_MOBILE.mp4", "SYNOPHOTO_FILM.mp4")
# Formats browsers can render directly in <img> without server-side conversion.
WEB_IMAGE_EXT = frozenset({"jpg", "jpeg", "png", "webp", "gif", "avif", "bmp"})
# Non-web formats Pillow (+ pillow-heif) can decode at full resolution for deep zoom.
RENDER_IMAGE_EXT = frozenset({"heic", "heif", "tif", "tiff"})
# Disk budget for cached full-resolution JPEG renders of non-web formats.
FULL_CACHE_MAX_BYTES = 512 * 1024 * 1024

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_full_prune_lock = threading.Lock()


def _within(candidate: Path, root: Path) -> bool:
    """True if ``candidate`` resolves inside ``root`` (blocks symlink escapes)."""
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def eadir(path: Path) -> Path:
    return path.parent / "@eaDir" / path.name


def synology_thumb(path: Path, size: str, root: Path | None = None) -> Path | None:
    d = eadir(path)
    bound = root if root is not None else path.parent
    for name in SIZES[size][0]:
        p = d / name
        if p.is_file() and _within(p, bound):
            return p
    return None


def synology_film(path: Path, root: Path | None = None) -> Path | None:
    d = eadir(path)
    bound = root if root is not None else path.parent
    for name in FILM_NAMES:
        p = d / name
        if p.is_file() and _within(p, bound):
            return p
    return None


def _lock_for(key: str) -> threading.Lock:
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            if len(_locks) > 512:
                _locks.clear()
            lock = _locks[key] = threading.Lock()
        return lock


def placeholder(cache_dir: Path) -> Path:
    p = cache_dir / "placeholder-video.jpg"
    if not p.is_file():
        p.parent.mkdir(parents=True, exist_ok=True)
        im = Image.new("RGB", (320, 320), (48, 52, 60))
        d = ImageDraw.Draw(im)
        d.polygon([(130, 105), (130, 215), (220, 160)], fill=(235, 235, 240))
        tmp = p.with_suffix(".tmp")
        im.save(tmp, "JPEG", quality=85)
        os.replace(tmp, p)
    return p


def generated_thumb(cache_dir: Path, photo_id: int, mtime: float, src: Path, size: str) -> Path | None:
    target = SIZES[size][1]
    out = cache_dir / "thumbs" / f"{photo_id % 1000:03d}" / f"{photo_id}_{size}_{int(mtime)}.jpg"
    if out.is_file():
        return out
    with _lock_for(str(out)):
        if out.is_file():
            return out
        try:
            with Image.open(src) as im:
                if im.format == "JPEG":
                    im.draft("RGB", (target, target))
                im = ImageOps.exif_transpose(im)
                im.thumbnail((target, target), Image.Resampling.LANCZOS)
                if im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                out.parent.mkdir(parents=True, exist_ok=True)
                # Drop thumbnails of older versions of this file.
                for old in out.parent.glob(f"{photo_id}_{size}_*.jpg"):
                    old.unlink(missing_ok=True)
                tmp = out.with_suffix(".tmp")
                im.save(tmp, "JPEG", quality=82, optimize=True)
                os.replace(tmp, out)
                return out
        except Exception as exc:
            log.debug("Thumbnail generation failed for %s: %s", src, exc)
            return None


def thumb_for(cache_dir: Path, row, path: Path, size: str, root: Path | None = None) -> Path:
    """Best available thumbnail file for a photo row (never raises)."""
    p = synology_thumb(path, size, root=root)
    if p:
        return p
    if row["kind"] == "image":
        p = generated_thumb(cache_dir, row["id"], row["mtime"], path, size)
        if p:
            return p
    return placeholder(cache_dir)


def ocr_source(path: Path, root: Path | None = None) -> Path:
    """Image to OCR: Synology's 1280px XL thumbnail if present (fast to decode), else the original."""
    return synology_thumb(path, "xl", root=root) or path


def _prune_full_cache(full_dir: Path, max_bytes: int = FULL_CACHE_MAX_BYTES, keep: Path | None = None) -> None:
    """Drop oldest full-resolution renders if the cache grows past ``max_bytes``."""
    with _full_prune_lock:
        entries: list[tuple[float, int, Path]] = []
        total = 0
        try:
            for p in full_dir.iterdir():
                if p.suffix != ".jpg":
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                entries.append((st.st_mtime, st.st_size, p))
                total += st.st_size
        except OSError:
            return
        if total <= max_bytes:
            return
        target = int(max_bytes * 0.8)
        entries.sort()
        for _mtime, size, p in entries:
            if total <= target:
                break
            if keep is not None and p == keep:
                continue
            try:
                p.unlink(missing_ok=True)
                total -= size
            except OSError:
                pass


def full_view_jpeg(
    cache_dir: Path,
    photo_id: int,
    mtime: float,
    src: Path,
    *,
    max_cache_bytes: int = FULL_CACHE_MAX_BYTES,
) -> Path | None:
    """Render a non-web image (e.g. HEIC/TIFF) to a cached full-resolution JPEG."""
    full_dir = cache_dir / "full"
    out = full_dir / f"{photo_id}_{int(mtime)}.jpg"
    if out.is_file():
        return out
    with _lock_for(str(out)):
        if out.is_file():
            return out
        tmp = out.with_suffix(".tmp")
        try:
            with Image.open(src) as im:
                icc = im.info.get("icc_profile")
                im = ImageOps.exif_transpose(im)
                if im.mode == "I;16":
                    im = im.point(lambda x: x >> 8).convert("L")
                elif im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                full_dir.mkdir(parents=True, exist_ok=True)
                for old in full_dir.glob(f"{photo_id}_*.jpg"):
                    old.unlink(missing_ok=True)
                save_kw: dict[str, object] = {"quality": 92, "optimize": True}
                if isinstance(icc, bytes) and icc:
                    save_kw["icc_profile"] = icc
                im.save(tmp, "JPEG", **save_kw)
                os.replace(tmp, out)
            _prune_full_cache(full_dir, max_cache_bytes, keep=out)
            return out
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            log.debug("Full-resolution render failed for %s: %s", src, exc)
            return None


def remove_cached(cache_dir: Path, photo_id: int) -> None:
    for d in (cache_dir / "thumbs" / f"{photo_id % 1000:03d}", cache_dir / "full"):
        if d.is_dir():
            for old in d.glob(f"{photo_id}_*.jpg"):
                old.unlink(missing_ok=True)
