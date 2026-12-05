"""PhotoAtlas — photo map and OCR keyword search for Synology Photos libraries."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

__version__ = "1.0.7"

PACKAGE_DIR = Path(__file__).resolve().parent
# In the repo this is <repo>/, inside the .spk it is <target>/ — both keep
# bundled data (OCR models, GeoNames database) under "resources/".
INSTALL_ROOT = PACKAGE_DIR.parents[1]
RESOURCES_DIR = INSTALL_ROOT / "resources"
STATIC_DIR = PACKAGE_DIR / "static"

_build_cache: tuple[tuple[tuple[int, int] | None, ...], dict[str, str | None]] | None = None


def app_version() -> str:
    """Installed package version (e.g. '1.0.0-0042' in an .spk, or __version__ in dev)."""
    try:
        text = (PACKAGE_DIR / "_build.txt").read_text(encoding="utf-8").strip()
        if text:
            return text
    except OSError:
        pass
    return __version__


def _file_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def build_info(static_dir: Path | None = None) -> dict[str, str | None]:
    """Stable fingerprint of the deployed backend + web UI (unchanged across restarts)."""
    global _build_cache
    sdir = static_dir or STATIC_DIR
    build_txt = PACKAGE_DIR / "_build.txt"
    build_json = sdir / "build.json"
    index_html = sdir / "index.html"
    sw_js = sdir / "sw.js"

    use_cache = static_dir is None
    sig = (_file_sig(build_txt), _file_sig(build_json), _file_sig(index_html), _file_sig(sw_js))
    if use_cache and _build_cache is not None and _build_cache[0] == sig:
        return dict(_build_cache[1])

    version = app_version()
    ui_build: str | None = None
    try:
        data = json.loads(build_json.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("ui_build"), str) and data["ui_build"]:
            ui_build = data["ui_build"]
    except (OSError, ValueError):
        pass

    h = hashlib.sha256()
    h.update(version.encode("utf-8"))
    h.update(b"\0")
    if ui_build:
        h.update(ui_build.encode("utf-8"))
    h.update(b"\0")
    for p in (index_html, sw_js):
        try:
            h.update(p.read_bytes())
        except OSError:
            pass
        h.update(b"\0")

    info: dict[str, str | None] = {
        "version": version,
        "build": h.hexdigest()[:12],
        "ui_build": ui_build,
    }
    if use_cache:
        _build_cache = (sig, info)
    return dict(info)
