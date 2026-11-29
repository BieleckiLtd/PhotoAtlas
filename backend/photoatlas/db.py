"""SQLite storage: photo index, FTS5 search table, embeddings, sessions, key/value meta."""

from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .extensions import load_extensions
from .textnorm import date_search_text, fold

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS photos (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    space         TEXT NOT NULL,
    relpath       TEXT NOT NULL,            -- path inside the space root, '/' separated
    folder        TEXT NOT NULL,            -- relpath of the parent folder ('' = root)
    filename      TEXT NOT NULL,
    ext           TEXT NOT NULL,
    kind          TEXT NOT NULL,            -- 'image' | 'video'
    size          INTEGER NOT NULL,
    mtime         REAL NOT NULL,
    taken_at      TEXT,                     -- local wall-clock time, ISO 8601
    taken_ts      INTEGER,                  -- taken_at as seconds (wall clock read as UTC), for sorting/filtering
    tz_offset     TEXT,
    date_source   TEXT,                     -- exif | video | filename | mtime
    lat           REAL,
    lon           REAL,
    alt           REAL,
    width         INTEGER,
    height        INTEGER,
    orientation   INTEGER,
    duration      REAL,
    camera        TEXT,
    place_name    TEXT,
    place_city    TEXT,
    place_admin1  TEXT,
    place_country TEXT,
    place_cc      TEXT,
    place_names   TEXT,                     -- extra searchable names (alternate spellings, Polish names)
    place_version INTEGER NOT NULL DEFAULT 0,
    hidden        INTEGER NOT NULL DEFAULT 0, -- 1 = motion part of a Live Photo
    live_video_id INTEGER,
    ocr_status    INTEGER NOT NULL DEFAULT 0, -- 0 pending, 1 done, 2 failed, 3 not applicable
    ocr_text      TEXT,
    ocr_boxes     TEXT,                     -- JSON [[text, x1, y1, ..., y4], ...] (fractions of the upright image)
    embed_status  INTEGER NOT NULL DEFAULT 0, -- semantic vector: 0 pending, 1 done, 2 failed, 3 not applicable
    indexed_at    REAL,
    UNIQUE (space, relpath)
);
CREATE INDEX IF NOT EXISTS photos_space_ts ON photos (space, taken_ts);
CREATE INDEX IF NOT EXISTS photos_ts ON photos (taken_ts);
CREATE INDEX IF NOT EXISTS photos_geo ON photos (lat, lon) WHERE lat IS NOT NULL;
CREATE INDEX IF NOT EXISTS photos_ocr ON photos (ocr_status, kind);

CREATE VIRTUAL TABLE IF NOT EXISTS photos_fts USING fts5 (
    ocr, place, path, date,
    tokenize = 'unicode61 remove_diacritics 2',
    prefix = '2 3'
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    username   TEXT NOT NULL,
    created    REAL NOT NULL,
    expires    REAL NOT NULL,
    last_seen  REAL NOT NULL,
    ip         TEXT,
    user_agent TEXT
);
CREATE INDEX IF NOT EXISTS sessions_expires ON sessions (expires);

-- Semantic search: one EmbeddingGemma 2 vector per photo (see embed.py).
CREATE TABLE IF NOT EXISTS embeddings (
    photo_id INTEGER PRIMARY KEY,           -- photos.id
    model    TEXT NOT NULL,                 -- model + preprocessing; vectors of another model are ignored
    vec      BLOB NOT NULL                  -- float16, L2-normalised
);
"""


def connect(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-16000")
    return conn


def _chmod_db_files(path: Path | str) -> None:
    if os.name != "posix":
        return
    base = str(path)
    for candidate in (base, f"{base}-wal", f"{base}-shm"):
        try:
            if os.path.exists(candidate):
                os.chmod(candidate, 0o600)
        except OSError:
            pass


def init_db(path: Path | str) -> None:
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
        if get_meta(conn, "schema_version") is None:
            set_meta(conn, "schema_version", str(SCHEMA_VERSION))
            set_meta(conn, "generation", "0")
        _migrate(conn)
        for ext in load_extensions():
            fn = getattr(ext, "init_db", None)
            if callable(fn):
                fn(conn)
    finally:
        conn.close()
        _chmod_db_files(path)


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring an index created by an older version up to date (columns are only ever added)."""
    with tx(conn):  # write lock first: two processes starting together must not both alter the table
        cols = {r[1] for r in conn.execute("PRAGMA table_info(photos)")}
        if "ocr_boxes" not in cols:
            conn.execute("ALTER TABLE photos ADD COLUMN ocr_boxes TEXT")
            # Text found before line positions were stored: read those photos again so the
            # viewer can offer it as selectable text. Their text stays searchable meanwhile.
            conn.execute("UPDATE photos SET ocr_status = 0 WHERE ocr_status = 1 AND ocr_text IS NOT NULL")
        if "embed_status" not in cols:
            conn.execute("ALTER TABLE photos ADD COLUMN embed_status INTEGER NOT NULL DEFAULT 0")
        conn.execute("CREATE INDEX IF NOT EXISTS photos_embed ON photos (embed_status, kind)")
        set_meta(conn, "schema_version", str(SCHEMA_VERSION))


@contextmanager
def tx(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


class ConnectionPool:
    """One connection per thread (FastAPI runs sync endpoints in a thread pool)."""

    def __init__(self, path: Path | str):
        self.path = path
        self._local = threading.local()

    def get(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = connect(self.path)
            self._local.conn = conn
        return conn


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def bump_generation(conn: sqlite3.Connection) -> None:
    """Increment the library generation (used in ETags for map/listing caches)."""
    conn.execute(
        "INSERT INTO meta (key, value) VALUES ('generation', '1') "
        "ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + 1"
    )


def fts_columns(row: sqlite3.Row | dict) -> tuple[str, str, str, str]:
    place = " ".join(
        x
        for x in (
            row["place_name"], row["place_city"], row["place_admin1"],
            row["place_country"], row["place_names"],
        )
        if x
    )
    path = f"{row['folder']} {row['filename']}"
    return fold(row["ocr_text"]), fold(place), fold(path), date_search_text(row["taken_at"])


def update_fts(conn: sqlite3.Connection, photo_id: int) -> None:
    row = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
    conn.execute("DELETE FROM photos_fts WHERE rowid = ?", (photo_id,))
    if row is not None and not row["hidden"]:
        conn.execute(
            "INSERT INTO photos_fts (rowid, ocr, place, path, date) VALUES (?, ?, ?, ?, ?)",
            (photo_id, *fts_columns(row)),
        )


def delete_photo(conn: sqlite3.Connection, photo_id: int) -> None:
    conn.execute("DELETE FROM photos_fts WHERE rowid = ?", (photo_id,))
    conn.execute("DELETE FROM embeddings WHERE photo_id = ?", (photo_id,))
    conn.execute("UPDATE photos SET live_video_id = NULL WHERE live_video_id = ?", (photo_id,))
    conn.execute("DELETE FROM photos WHERE id = ?", (photo_id,))


def rebuild_fts(conn: sqlite3.Connection) -> int:
    with tx(conn):
        conn.execute("DELETE FROM photos_fts")
        n = 0
        for row in conn.execute("SELECT * FROM photos WHERE hidden = 0"):
            conn.execute(
                "INSERT INTO photos_fts (rowid, ocr, place, path, date) VALUES (?, ?, ?, ?, ?)",
                (row["id"], *fts_columns(row)),
            )
            n += 1
    return n
