"""Incremental library scanner (read-only).

Walks every space, compares (size, mtime) with the index, extracts metadata only
for new or changed files, pairs Live Photo halves, geocodes GPS positions and
removes rows for files that disappeared. It never writes to the photo folders.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import db
from .config import Config
from .geocode import GEOCODER_VERSION, Geocoder
from .metadata import LIVE_VIDEO_EXT, extract, kind_for, wallclock_ts
from .spaces import Space
from .thumbs import remove_cached

log = logging.getLogger(__name__)

CHUNK = 100
LIVE_MAX_SECONDS = 6.0


@dataclass
class ScanStats:
    files: int = 0
    added: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0
    errors: int = 0

    def changed(self) -> bool:
        return bool(self.added or self.updated or self.removed)


@dataclass
class ScanState:
    running: bool = False
    space: str | None = None
    files_seen: int = 0
    started: float | None = None
    finished: float | None = None
    last: dict = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "running": self.running, "space": self.space, "files_seen": self.files_seen,
                "started": self.started, "finished": self.finished, "last": dict(self.last),
            }


@dataclass
class _File:
    name: str
    kind: str
    size: int
    mtime: float


class Scanner:
    def __init__(self, cfg: Config, geocoder: Geocoder | None = None, state: ScanState | None = None):
        self.cfg = cfg
        self.geocoder = geocoder
        self.state = state or ScanState()
        self.exclude = set(cfg.library.exclude_dirs)
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    # ------------------------------------------------------------------
    def scan(self, spaces: list[Space]) -> dict[str, dict]:
        conn = db.connect(self.cfg.db_path)
        results: dict[str, dict] = {}
        with self.state._lock:
            self.state.running, self.state.started, self.state.files_seen = True, time.time(), 0
        try:
            for space in spaces:
                if self._stop.is_set():
                    break
                with self.state._lock:
                    self.state.space = space.id
                stats = self._scan_space(conn, space)
                if stats is not None:
                    results[space.id] = asdict(stats)
                    log.info("Scanned %s: %s", space.id, asdict(stats))
            self._prune_unknown_spaces(conn, spaces)
            self.ensure_geocoded(conn)
            with db.tx(conn):
                db.set_meta(conn, "last_scan", str(time.time()))
        finally:
            conn.close()
            with self.state._lock:
                self.state.running, self.state.space = False, None
                self.state.finished, self.state.last = time.time(), results
        return results

    def _prune_unknown_spaces(self, conn, spaces: list[Space]) -> None:
        """Drop rows of personal spaces whose folder no longer exists (user deleted)."""
        known = {s.id for s in spaces}
        rows = conn.execute("SELECT DISTINCT space FROM photos").fetchall()
        for (sid,) in rows:
            if sid in known:
                continue
            if sid.startswith("home:") and not Path(self.cfg.library.homes_dir or "/nonexistent").is_dir():
                continue  # homes not reachable at all (unmounted?): keep the index
            log.info("Removing index rows of vanished space %s", sid)
            with db.tx(conn):
                ids = [r[0] for r in conn.execute("SELECT id FROM photos WHERE space = ?", (sid,))]
                for pid in ids:
                    db.delete_photo(conn, pid)
                db.bump_generation(conn)
            for pid in ids:
                remove_cached(self.cfg.cache_dir, pid)

    # ------------------------------------------------------------------
    def _scan_space(self, conn, space: Space) -> ScanStats | None:
        root = space.root
        if not root.is_dir():
            log.warning("Space %s root %s is not accessible; skipping", space.id, root)
            return None
        stats = ScanStats()
        existing: dict[str, tuple[int, int, float]] = {
            r["relpath"]: (r["id"], r["size"], r["mtime"])
            for r in conn.execute("SELECT id, relpath, size, mtime FROM photos WHERE space = ?", (space.id,))
        }
        seen: set[int] = set()
        listed_dirs: set[str] = set()
        stack = [""]
        while stack:
            if self._stop.is_set():
                return stats
            rel_dir = stack.pop()
            abs_dir = root / rel_dir if rel_dir else root
            try:
                entries = list(os.scandir(abs_dir))
            except OSError as exc:
                stats.errors += 1
                log.warning("Cannot list %s: %s", abs_dir, exc)
                if not rel_dir:
                    return None
                continue
            listed_dirs.add(rel_dir)
            files: list[_File] = []
            for e in entries:
                name = e.name
                if name.startswith("."):
                    continue
                try:
                    if e.is_dir(follow_symlinks=False):
                        if name in self.exclude or name.startswith(("@", "#")):
                            continue
                        stack.append(f"{rel_dir}/{name}" if rel_dir else name)
                        continue
                    if not e.is_file(follow_symlinks=False):
                        continue
                    kind = kind_for(os.path.splitext(name)[1])
                    if kind is None:
                        continue
                    st = e.stat(follow_symlinks=False)
                    files.append(_File(name, kind, st.st_size, st.st_mtime))
                except OSError as exc:
                    stats.errors += 1
                    log.debug("stat failed for %s: %s", e.path, exc)
            if files:
                self._process_dir(conn, space, rel_dir, abs_dir, files, existing, seen, stats)

        # Deletions -----------------------------------------------------
        if stats.files == 0 and existing:
            log.warning("Space %s looks empty but index has %d rows; not deleting (unmounted?)", space.id, len(existing))
            return stats
        folder_ok: dict[str, bool] = {}

        def folder_gone(folder: str) -> bool:
            if folder in listed_dirs:
                return True
            if folder not in folder_ok:
                parts = folder.split("/") if folder else []
                excluded = any(p in self.exclude or p.startswith(("@", "#", ".")) for p in parts)
                folder_ok[folder] = excluded or not (root / folder).is_dir()
            return folder_ok[folder]

        to_delete = []
        for relpath, (pid, _s, _m) in existing.items():
            if pid in seen:
                continue
            folder = relpath.rsplit("/", 1)[0] if "/" in relpath else ""
            if folder_gone(folder):
                to_delete.append(pid)
        for i in range(0, len(to_delete), 500):
            with db.tx(conn):
                for pid in to_delete[i : i + 500]:
                    db.delete_photo(conn, pid)
            for pid in to_delete[i : i + 500]:
                remove_cached(self.cfg.cache_dir, pid)
        stats.removed = len(to_delete)
        if stats.changed():
            with db.tx(conn):
                db.bump_generation(conn)
        return stats

    def _process_dir(self, conn, space, rel_dir, abs_dir, files, existing, seen, stats) -> None:
        ids: dict[str, int] = {}
        durations: dict[str, float | None] = {}
        pending: list[tuple[_File, str, tuple | None]] = []
        for f in files:
            stats.files += 1
            relpath = f"{rel_dir}/{f.name}" if rel_dir else f.name
            ex = existing.get(relpath)
            if ex and ex[1] == f.size and abs(ex[2] - f.mtime) < 0.001:
                seen.add(ex[0])
                ids[f.name] = ex[0]
                stats.unchanged += 1
                continue
            pending.append((f, relpath, ex))
        with self.state._lock:
            self.state.files_seen += len(files)

        for i in range(0, len(pending), CHUNK):
            chunk = pending[i : i + CHUNK]
            prepared = []
            for f, relpath, ex in chunk:
                meta = extract(abs_dir / f.name, f.kind, f.mtime, self.cfg.library.timezone)
                place = None
                if meta.lat is not None and self.geocoder is not None:
                    try:
                        place = self.geocoder.lookup(meta.lat, meta.lon)
                    except Exception as exc:  # pragma: no cover
                        log.debug("Geocode failed: %s", exc)
                prepared.append((f, relpath, ex, meta, place))
            with db.tx(conn):
                for f, relpath, ex, meta, place in prepared:
                    values = {
                        "space": space.id, "relpath": relpath, "folder": rel_dir, "filename": f.name,
                        "ext": os.path.splitext(f.name)[1].lower().lstrip("."), "kind": f.kind,
                        "size": f.size, "mtime": f.mtime,
                        "taken_at": meta.taken_at.isoformat(), "taken_ts": wallclock_ts(meta.taken_at),
                        "tz_offset": meta.tz_offset, "date_source": meta.date_source,
                        "lat": meta.lat, "lon": meta.lon, "alt": meta.alt,
                        "width": meta.width, "height": meta.height, "orientation": meta.orientation,
                        "duration": meta.duration, "camera": meta.camera,
                        "place_name": place.name if place else None,
                        "place_city": place.city if place else None,
                        "place_admin1": place.admin1 if place else None,
                        "place_country": place.country if place else None,
                        "place_cc": place.cc if place else None,
                        "place_names": place.names if place else None,
                        "place_version": GEOCODER_VERSION if self.geocoder is not None else 0,
                        "ocr_status": 0 if f.kind == "image" else 3,
                        "ocr_text": None,
                        "ocr_boxes": None,
                        "embed_status": 0,
                        "indexed_at": time.time(),
                    }
                    cols = list(values)
                    if ex:
                        sets = ", ".join(f"{c} = :{c}" for c in cols)
                        conn.execute(f"UPDATE photos SET {sets} WHERE id = :id", {**values, "id": ex[0]})
                        conn.execute("DELETE FROM embeddings WHERE photo_id = ?", (ex[0],))
                        pid = ex[0]
                        stats.updated += 1
                    else:
                        cur = conn.execute(
                            f"INSERT INTO photos ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})",
                            values,
                        )
                        pid = cur.lastrowid
                        existing[relpath] = (pid, f.size, f.mtime)
                        stats.added += 1
                    seen.add(pid)
                    ids[f.name] = pid
                    durations[f.name] = meta.duration
                    db.update_fts(conn, pid)
        self._pair_live_photos(conn, space, rel_dir, files, ids, durations)

    def _pair_live_photos(self, conn, space, rel_dir, files, ids, durations) -> None:
        images = {os.path.splitext(f.name)[0].lower(): f.name for f in files if f.kind == "image"}
        pairs: dict[int, int] = {}  # video id -> image id
        for f in files:
            stem, ext = os.path.splitext(f.name)
            if f.kind != "video" or ext.lower() not in LIVE_VIDEO_EXT:
                continue
            img = images.get(stem.lower())
            if img is None or f.name not in ids or img not in ids:
                continue
            if f.name in durations:
                dur = durations[f.name]
            else:  # unchanged file: use the stored duration
                row = conn.execute("SELECT duration FROM photos WHERE id = ?", (ids[f.name],)).fetchone()
                dur = row[0] if row else None
            if dur is not None and dur > LIVE_MAX_SECONDS:
                continue
            pairs[ids[f.name]] = ids[img]

        current = conn.execute(
            "SELECT id, hidden, live_video_id FROM photos WHERE space = ? AND folder = ? "
            "AND (hidden = 1 OR live_video_id IS NOT NULL)",
            (space.id, rel_dir),
        ).fetchall()
        cur_hidden = {r["id"] for r in current if r["hidden"]}
        cur_links = {r["id"]: r["live_video_id"] for r in current if r["live_video_id"] is not None}
        want_links = {img: vid for vid, img in pairs.items()}
        if cur_hidden == set(pairs) and cur_links == want_links:
            return
        with db.tx(conn):
            for vid in cur_hidden - set(pairs):
                conn.execute("UPDATE photos SET hidden = 0 WHERE id = ?", (vid,))
                db.update_fts(conn, vid)
            for img in set(cur_links) - set(want_links):
                conn.execute("UPDATE photos SET live_video_id = NULL WHERE id = ?", (img,))
            for vid, img in pairs.items():
                if vid not in cur_hidden:
                    conn.execute("UPDATE photos SET hidden = 1 WHERE id = ?", (vid,))
                    db.update_fts(conn, vid)
                if cur_links.get(img) != vid:
                    conn.execute("UPDATE photos SET live_video_id = ? WHERE id = ?", (vid, img))
            db.bump_generation(conn)

    # ------------------------------------------------------------------
    def ensure_geocoded(self, conn) -> int:
        """(Re)geocode rows with GPS that were indexed without (or with an older) geocoder."""
        if self.geocoder is None:
            return 0
        n = 0
        while True:
            rows = conn.execute(
                "SELECT id, lat, lon FROM photos WHERE lat IS NOT NULL AND place_version != ? LIMIT 500",
                (GEOCODER_VERSION,),
            ).fetchall()
            if not rows:
                break
            with db.tx(conn):
                for r in rows:
                    p = self.geocoder.lookup(r["lat"], r["lon"])
                    conn.execute(
                        "UPDATE photos SET place_name=?, place_city=?, place_admin1=?, place_country=?, "
                        "place_cc=?, place_names=?, place_version=? WHERE id=?",
                        (
                            p.name if p else None, p.city if p else None, p.admin1 if p else None,
                            p.country if p else None, p.cc if p else None, p.names if p else None,
                            GEOCODER_VERSION, r["id"],
                        ),
                    )
                    db.update_fts(conn, r["id"])
                    n += 1
                db.bump_generation(conn)
        if n:
            log.info("Geocoded %d photos", n)
        return n
