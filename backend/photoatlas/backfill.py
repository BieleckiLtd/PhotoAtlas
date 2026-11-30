"""PC backfill: let a faster computer work through the text recognition and visual search queues.

A NAS like a Celeron N3060 needs ~40 s per photo for text recognition and ~50 s for
visual search, so a big existing library takes weeks. Instead, ``tools/backfill.py``
on a PC asks the NAS for a batch of waiting photos, computes the results with the
same models and settings, and sends them back:

    ssh nas sudo -u PhotoAtlas photoatlas backfill-export --limit 500 > batch.tar
    python tools/backfill.py ...            (does all of this in a loop)
    ssh nas sudo -u PhotoAtlas photoatlas backfill-import - < results.npz

The export is a tar stream: ``manifest.json`` first (settings + photo list), then the
images the NAS itself would read (the Synology thumbnails, else the original). The
import is an .npz file; results for photos that changed or were finished in the
meantime are skipped, exactly like the NAS workers do.
"""

from __future__ import annotations

import io
import json
import logging
import tarfile
import time
from pathlib import Path
from typing import BinaryIO

import numpy as np

from . import db
from .embed import (
    PENDING_SQL as EMBED_PENDING_SQL,
    _normalize,
    bump_embed_gen,
    configured_name,
    embed_source,
    is_enabled as semantic_enabled,
    store_vector,
    sync_model,
)
from .ocr import is_enabled as ocr_enabled
from .thumbs import ocr_source

log = logging.getLogger(__name__)

FORMAT = "photoatlas-backfill-1"
OCR_PENDING_SQL = "ocr_status = 0 AND kind = 'image' AND hidden = 0"


def export_pending(cfg, out: BinaryIO, limit: int = 500, ocr: bool = True, embed: bool = True) -> int:
    """Write a batch of photos still waiting for text recognition and/or visual search. Returns its size."""
    from .spaces import discover_spaces

    conn = db.connect(cfg.db_path)
    try:
        ocr = ocr and ocr_enabled(cfg, conn)
        embed = embed and semantic_enabled(cfg, conn)
        if embed:
            sync_model(conn, configured_name(cfg))
        wanted = [f"({OCR_PENDING_SQL})"] if ocr else []
        wanted += [f"({EMBED_PENDING_SQL})"] if embed else []
        rows = []
        if wanted:
            rows = conn.execute(
                "SELECT id, space, relpath, kind, size, mtime, ocr_status, embed_status, hidden FROM photos "
                f"WHERE {' OR '.join(wanted)} ORDER BY taken_ts DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        pending = {
            "ocr": conn.execute(f"SELECT COUNT(*) FROM photos WHERE {OCR_PENDING_SQL}").fetchone()[0] if ocr else 0,
            "embed": conn.execute(f"SELECT COUNT(*) FROM photos WHERE {EMBED_PENDING_SQL}").fetchone()[0] if embed else 0,
        }
    finally:
        conn.close()

    spaces = {sp.id: sp for sp in discover_spaces(cfg)}
    items, files = [], {}
    for row in rows:
        space = spaces.get(row["space"])
        path = space.resolve(row["relpath"]) if space else None
        if path is None or not path.is_file():
            continue  # the NAS worker marks these quickly on its own
        item = {"id": row["id"], "size": row["size"], "mtime": row["mtime"], "ocr": None, "embed": None}
        srcs = {}
        if ocr and row["ocr_status"] == 0 and row["kind"] == "image":
            srcs["ocr"] = ocr_source(path, root=space.root)
        if embed and row["embed_status"] == 0:
            src = embed_source(path, row["kind"], root=space.root)
            if src is not None:
                srcs["embed"] = src
        for task, src in srcs.items():
            arc = next((a for a, p in files.items() if p == src), None)
            if arc is None:
                arc = f"img/{row['id']}_{task[0]}{src.suffix.lower()}"
                files[arc] = src
            item[task] = arc
        if item["ocr"] or item["embed"]:
            items.append(item)

    s = cfg.semantic
    manifest = {
        "format": FORMAT,
        "ocr": {"min_score": cfg.ocr.min_score, "max_side": cfg.ocr.max_side} if ocr else None,
        "embed": {
            "model": configured_name(cfg), "text_dtype": s.text_dtype, "vision_dtype": s.vision_dtype,
            "image_tokens": s.image_tokens,
        } if embed else None,
        "pending": pending,
        "items": items,
    }
    with tarfile.open(fileobj=out, mode="w|") as tar:
        data = json.dumps(manifest).encode()
        ti = tarfile.TarInfo("manifest.json")
        ti.size, ti.mtime = len(data), int(time.time())
        tar.addfile(ti, io.BytesIO(data))
        for arc, src in files.items():
            try:
                tar.add(str(src), arcname=arc, recursive=False)
            except OSError as exc:  # the PC reports the photo as not done; it stays queued
                log.warning("Cannot export %s: %s", src, exc)
    return len(items)


def export_vectors(cfg, out: BinaryIO) -> int:
    """Write every stored visual search vector (.npz) so search cutoffs can be measured on a PC."""
    conn = db.connect(cfg.db_path)
    try:
        rows = conn.execute(
            "SELECT e.photo_id, p.kind, p.relpath, length(coalesce(p.ocr_text, '')), e.vec FROM embeddings e "
            "JOIN photos p ON p.id = e.photo_id WHERE e.model = ? AND p.hidden = 0 ORDER BY e.photo_id",
            (configured_name(cfg),),
        ).fetchall()
    finally:
        conn.close()
    buf = io.BytesIO()
    np.savez(
        buf,
        model=np.array(configured_name(cfg)),
        ids=np.array([r[0] for r in rows], np.int64),
        kinds=np.array([r[1] for r in rows]),
        paths=np.array([r[2] for r in rows]),
        text_len=np.array([r[3] for r in rows], np.int64),
        vecs=np.frombuffer(b"".join(r[4] for r in rows), np.float16).reshape(len(rows), -1),
    )
    out.write(buf.getvalue())
    return len(rows)


def write_results(fh: BinaryIO, ocr: list[dict], embed_model: str | None, vectors: list[tuple[dict, np.ndarray]]) -> None:
    """The PC side: ocr = [{id, size, mtime, text, boxes}], vectors = [(item, vec)]."""
    dim = len(vectors[0][1]) if vectors else 0
    np.savez_compressed(
        fh,
        format=np.array(FORMAT),
        ocr_json=np.frombuffer(json.dumps(ocr, ensure_ascii=False).encode(), np.uint8),
        model=np.array(embed_model or ""),
        ids=np.array([it["id"] for it, _ in vectors], np.int64),
        sizes=np.array([it["size"] for it, _ in vectors], np.int64),
        mtimes=np.array([it["mtime"] for it, _ in vectors], np.float64),
        vecs=np.array([v for _, v in vectors], np.float32).reshape(len(vectors), dim),
    )


def import_results(cfg, fh: BinaryIO) -> dict[str, int]:
    """Store results computed on a PC. Returns counts of stored and skipped results."""
    data = np.load(io.BytesIO(fh.read()), allow_pickle=False)
    if str(data["format"]) != FORMAT:
        raise ValueError("not a PhotoAtlas backfill result file")
    ocr = json.loads(data["ocr_json"].tobytes().decode()) if data["ocr_json"].size else []
    ids = data["ids"]
    counts = {"ocr": 0, "ocr_skipped": 0, "embed": 0, "embed_skipped": 0}
    conn = db.connect(cfg.db_path)
    try:
        name = str(data["model"])
        if len(ids):
            if name != configured_name(cfg):
                raise ValueError(f"vectors were made with {name!r}, this NAS uses {configured_name(cfg)!r}")
            sync_model(conn, name)
        with db.tx(conn):
            for r in ocr:
                cur = conn.execute(
                    "UPDATE photos SET ocr_status = 1, ocr_text = ?, ocr_boxes = ? "
                    "WHERE id = ? AND ocr_status = 0 AND size = ? AND mtime = ?",
                    (r.get("text") or None, r.get("boxes") or None, r["id"], r["size"], r["mtime"]),
                )
                if cur.rowcount:
                    counts["ocr"] += 1
                    if r.get("text"):
                        db.update_fts(conn, r["id"])
                else:
                    counts["ocr_skipped"] += 1
            for pid, size, mtime, vec in zip(ids.tolist(), data["sizes"].tolist(), data["mtimes"].tolist(), data["vecs"]):
                if store_vector(conn, pid, size, mtime, name, _normalize(vec[None, :])[0]):
                    counts["embed"] += 1
                else:
                    counts["embed_skipped"] += 1
            if counts["embed"]:
                bump_embed_gen(conn)
            if counts["ocr"] or counts["embed"]:
                db.bump_generation(conn)
    finally:
        conn.close()
    return counts


def read_export(tar_path: Path, dest: Path) -> dict:
    """The PC side: unpack an export into ``dest`` and return its manifest."""
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, mode="r:") as tar:
        tar.extractall(dest, filter="data")
    manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("format") != FORMAT:
        raise ValueError("not a PhotoAtlas backfill export")
    return manifest
