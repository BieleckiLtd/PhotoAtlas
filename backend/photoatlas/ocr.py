"""OCR of text visible in photos (RapidOCR / PaddleOCR ONNX models, Latin script: PL + EN).

Runs in a separate low-priority worker process (``photoatlas ocr-worker``) so the
~300 MB ONNX runtime and the CPU load never touch the web server. Newest photos
are processed first; Synology's 1280px thumbnail is used as input when present.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import sys
import time
from pathlib import Path
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageOps

from . import db
from .config import Config
from .spaces import discover_spaces
from .thumbs import ocr_source

log = logging.getLogger(__name__)


class OcrLine(NamedTuple):
    text: str
    score: float
    # Corners (top-left, top-right, bottom-right, bottom-left) as fractions of the
    # upright image's width/height: x1, y1, x2, y2, x3, y3, x4, y4.
    box: tuple[float, ...]


def boxes_json(lines: list[OcrLine]) -> str | None:
    """Compact storage for the viewer's selectable text layer: [[text, x1, y1, ..., y4], ...]."""
    if not lines:
        return None
    return json.dumps([[ln.text, *ln.box] for ln in lines], ensure_ascii=False, separators=(",", ":"))


class OcrEngine:
    def __init__(self, model_dir: Path, threads: int = 2, min_score: float = 0.6, max_side: int = 1600):
        from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

        if not model_dir.is_dir():
            model_dir.mkdir(parents=True, exist_ok=True)
        self.min_score = min_score
        self.max_side = max_side
        self.engine = RapidOCR(
            params={
                "Global.log_level": "error",
                "Global.model_root_dir": str(model_dir),
                "Global.use_cls": False,
                "Rec.lang_type": LangRec.LATIN,
                "Rec.ocr_version": OCRVersion.PPOCRV5,
                "Rec.model_type": ModelType.MOBILE,
                "EngineConfig.onnxruntime.intra_op_num_threads": threads,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            }
        )

    def read_image(self, im: Image.Image) -> list[OcrLine]:
        im = ImageOps.exif_transpose(im)
        if im.mode != "RGB":
            im = im.convert("RGB")
        if max(im.size) > self.max_side:
            im.thumbnail((self.max_side, self.max_side), Image.Resampling.LANCZOS)
        w, h = im.size
        arr = np.asarray(im)[:, :, ::-1].copy()  # RGB -> BGR (OpenCV order)
        result = self.engine(arr)
        txts = getattr(result, "txts", None) or ()
        scores = getattr(result, "scores", None) or ()
        boxes = getattr(result, "boxes", None)
        if boxes is None or len(boxes) != len(txts):
            boxes = [None] * len(txts)
        out = []
        for text, score, quad in zip(txts, scores, boxes):
            text = " ".join(str(text).split())
            if score >= self.min_score and sum(c.isalnum() for c in text) >= 2:
                box: tuple[float, ...] = ()
                if quad is not None:
                    flat = np.asarray(quad, dtype=float).reshape(-1)[:8]
                    box = tuple(round(min(1.0, max(0.0, v / (w if k % 2 == 0 else h))), 4) for k, v in enumerate(flat))
                out.append(OcrLine(text, float(score), box))
        return out

    def read_path(self, path: Path) -> list[OcrLine]:
        with Image.open(path) as im:
            if im.format == "JPEG":
                im.draft("RGB", (self.max_side, self.max_side))
            return self.read_image(im)

    def recognize_image(self, im: Image.Image) -> list[tuple[str, float]]:
        return [(ln.text, ln.score) for ln in self.read_image(im)]

    def recognize_path(self, path: Path) -> list[tuple[str, float]]:
        return [(ln.text, ln.score) for ln in self.read_path(path)]


def is_enabled(cfg, conn=None) -> bool:
    """Whether text recognition runs: the switch in Settings (SQLite) overrides the TOML default."""
    if conn is not None:
        val = db.get_meta(conn, "ocr_enabled")
        if val in ("0", "1"):
            return val == "1"
    return bool(cfg.ocr.enabled)


def set_enabled(conn, enabled: bool) -> None:
    with db.tx(conn):
        db.set_meta(conn, "ocr_enabled", "1" if enabled else "0")


def pending_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM photos WHERE ocr_status = 0 AND kind = 'image' AND hidden = 0").fetchone()[0]


def run_worker(cfg: Config, once: bool = True) -> int:
    """Process pending photos until the queue is empty. Returns number processed."""
    if hasattr(os, "nice") and cfg.ocr.nice:
        try:
            os.nice(cfg.ocr.nice)
        except OSError:
            pass
    stopping = False

    def _stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, _stop)
    spaces = {s.id: s for s in discover_spaces(cfg)}
    engine = OcrEngine(cfg.ocr_model_dir(), cfg.ocr.threads, cfg.ocr.min_score, cfg.ocr.max_side)
    conn = db.connect(cfg.db_path)
    done = 0
    try:
        while not stopping:
            rows = conn.execute(
                "SELECT id, space, relpath, size, mtime FROM photos WHERE ocr_status = 0 AND kind = 'image' AND hidden = 0 "
                "ORDER BY taken_ts DESC LIMIT ?",
                (cfg.ocr.batch,),
            ).fetchall()
            if not rows:
                if once:
                    break
                time.sleep(60)
                continue
            for row in rows:
                if stopping:
                    break
                space = spaces.get(row["space"])
                path = space.resolve(row["relpath"]) if space else None
                status, text, boxes = 2, None, None
                t0 = time.monotonic()
                if path is not None and path.is_file():
                    try:
                        lines = engine.read_path(ocr_source(path, root=space.root))
                        text = "\n".join(ln.text for ln in lines) or None
                        boxes = boxes_json([ln for ln in lines if len(ln.box) == 8])
                        status = 1
                    except Exception as exc:
                        log.warning("OCR failed for %s: %s", path, exc)
                with db.tx(conn):
                    cur = conn.execute(
                        "UPDATE photos SET ocr_status = ?, ocr_text = ?, ocr_boxes = ? "
                        "WHERE id = ? AND ocr_status = 0 AND size = ? AND mtime = ?",
                        (status, text, boxes, row["id"], row["size"], row["mtime"]),
                    )
                    if text and cur.rowcount:
                        db.update_fts(conn, row["id"])
                        db.bump_generation(conn)
                done += 1
                log.debug("OCR %s in %.2fs: %r", row["relpath"], time.monotonic() - t0, (text or "")[:80])
    finally:
        conn.close()
    log.info("OCR worker processed %d photos", done)
    return done


def main_ocr_test(cfg: Config, paths: list[str]) -> None:
    engine = OcrEngine(cfg.ocr_model_dir(), cfg.ocr.threads, cfg.ocr.min_score, cfg.ocr.max_side)
    for p in paths:
        t0 = time.monotonic()
        lines = engine.recognize_path(Path(p))
        sys.stdout.write(f"== {p} ({time.monotonic() - t0:.2f}s)\n")
        for text, score in lines:
            sys.stdout.write(f"  {score:.2f}  {text}\n")
