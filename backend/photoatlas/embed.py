"""Semantic search: EmbeddingGemma 2 puts photos and text queries into one vector space.

A photo is embedded once, in the low-priority worker process (``photoatlas
embed-worker``): the vision encoder turns the picture into soft tokens, and
the text model encodes them into one L2-normalised vector. A search phrase goes
through the text model only (~1 s on the NAS), and the photos whose vectors are
clearly closer to it than the rest of the library match. "donkey" (or "osioł")
finds donkeys without any keyword anywhere.

On a Celeron N3060 a photo takes ~50 s, so the existing library is embedded once
on a PC instead (``tools/embed_backfill.py`` + ``embed-export`` / ``embed-import``);
the NAS then keeps up with new photos itself.

Model: onnx-community/embeddinggemma-2-ONNX (Apache-2.0), run with onnxruntime.
The preprocessing mirrors transformers.js' Gemma4ImageProcessor and
EmbeddingGemma2Processor (checked against it: cosine similarity > 0.9999).
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import os
import re
import shutil
import signal
import tarfile
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import BinaryIO, Callable

import httpx
import numpy as np
from PIL import Image, ImageOps

from . import db
from .textnorm import MONTHS_EN, MONTHS_PL, tokens
from .thumbs import _within, eadir

log = logging.getLogger(__name__)

QUERY_PREFIX = "task: search result | query: "
MODEL_ID = "embeddinggemma-2"
HF_REPO = "onnx-community/embeddinggemma-2-ONNX"
HF_REVISION = "daa72c51243991dfcaf9f9137d2c573d8f7790c0"
HF_BASE_URL = f"https://huggingface.co/{HF_REPO}/resolve/{HF_REVISION}/"
CONFIG_FILES = ("config.json", "processor_config.json", "tokenizer.json", "tokenizer_config.json")
FILE_SUFFIX = {"fp32": "", "fp16": "_fp16", "q8": "_quantized", "q4": "_q4", "q4f16": "_q4f16"}
HF_SHA256: dict[str, str] = {
    "config.json": "8d011bfe08b5e345bbe0b81e5c6fd02c381920b345b986047bc2a33ce7b90d1d",
    "processor_config.json": "168f6a08522f3ce5dea596d94d003af2fd691742d4f41fe1f9d8cce76bfbf69c",
    "tokenizer.json": "4d777ef5bdc1aa36227abdfb77c3e49e7b9c892d16e1b6bda41c393504828be4",
    "tokenizer_config.json": "17bd5d6e9364ca49a534e1502076593317c298d4a663623091ed45388f004874",
    "onnx/model.onnx": "bc47de15f81208a5c99e5ab10f746d5e33b51ea228b7dc0bef9c133a94f1c1c3",
    "onnx/model.onnx_data": "9fd452bfc6916e5a92f080f8dada35598ca4512b21c65897d4c5974d5f9630a2",
    "onnx/model_fp16.onnx": "a49e227d7e0e5f4ee606d79879d084264366367bc6318f344ab179e35d4fd6a4",
    "onnx/model_fp16.onnx_data": "b9dbe09415d77c8686ba6e216a244086f4ada1608238c13f2bfaa587ba627207",
    "onnx/model_quantized.onnx": "d06edd601f851c633a2519304cbeb8dc6170d7ceb61b436625c17fb9b6e74953",
    "onnx/model_quantized.onnx_data": "278a7ff1248c3618e4bd11a607fc54f7bdc7778854230f3956d3f86bd9db4f3b",
    "onnx/model_q4.onnx": "f9eeba97acddf139b8ee2ddf04bc30dceafa88de93fadf74d7644e0d61a477a9",
    "onnx/model_q4.onnx_data": "c3975f2d1ab7a1878ae31a7d7a9b7804a827aff3800b60dfceafce21cac3df49",
    "onnx/model_q4f16.onnx": "53feeced79582d661e30adeaa9829cea90d92b1c78347e26fd123773580f71d0",
    "onnx/model_q4f16.onnx_data": "c39fbaa1fb4221f04beb82786a06b81999c514fd39e84fcd58ef79413c87fa56",
    "onnx/vision_encoder.onnx": "a3fb44f8b5b152cfee6afe16e2cd69e774b7e1d3b822d1db1190ddf7b08b575e",
    "onnx/vision_encoder.onnx_data": "ca8d28c99feb8129618f141978a27adae25090e0dadb68a30c235e191c01e37e",
    "onnx/vision_encoder_fp16.onnx": "3e2b6d5648a3ae61b572cc3ec0a23b13ebfda3b63e3c9c343c593636392a879c",
    "onnx/vision_encoder_fp16.onnx_data": "9f374070808b8b96252f7d04c9c4eae34df60283473fde5a3fbf4d9205495e19",
    "onnx/vision_encoder_quantized.onnx": "bb0de2df53a2448a32dc7908a187c168c8afd514d4d6f674f7f46024875fa4e3",
    "onnx/vision_encoder_quantized.onnx_data": "3dabd69c0a36e9a8771ad82030dde74daa5a0e02b7047a5d3f3382b1137bab89",
    "onnx/vision_encoder_q4.onnx": "7ea284226d4938f0ad921ab091f1d80a9ca699aa802984ef5cd5eec4f4761d96",
    "onnx/vision_encoder_q4.onnx_data": "0a9d6c927334f152a33dd90874f65d6ea5228999abe6a450d3f7813677fa704c",
    "onnx/vision_encoder_q4f16.onnx": "55975fba53928162eee37e9eea2a69965c10c0411ed14c24ea149efa55a8aa68",
    "onnx/vision_encoder_q4f16.onnx_data": "842f996aff092e300c966266ae0cc60771c6ca16282fee04ca83f0f159bc6b33",
}
HF_SIZES: dict[str, int] = {
    "config.json": 5031,
    "processor_config.json": 1788,
    "tokenizer.json": 32170510,
    "tokenizer_config.json": 1599,
    "onnx/model.onnx": 421421,
    "onnx/model.onnx_data": 1084170240,
    "onnx/model_fp16.onnx": 425780,
    "onnx/model_fp16.onnx_data": 542085120,
    "onnx/model_quantized.onnx": 495165,
    "onnx/model_quantized.onnx_data": 313724928,
    "onnx/model_q4.onnx": 490742,
    "onnx/model_q4.onnx_data": 174028800,
    "onnx/model_q4f16.onnx": 495298,
    "onnx/model_q4f16.onnx_data": 156862464,
    "onnx/vision_encoder.onnx": 121253,
    "onnx/vision_encoder.onnx_data": 671026176,
    "onnx/vision_encoder_fp16.onnx": 112253,
    "onnx/vision_encoder_fp16.onnx_data": 335513088,
    "onnx/vision_encoder_quantized.onnx": 162495,
    "onnx/vision_encoder_quantized.onnx_data": 195228672,
    "onnx/vision_encoder_q4.onnx": 159400,
    "onnx/vision_encoder_q4.onnx_data": 108957696,
    "onnx/vision_encoder_q4f16.onnx": 150693,
    "onnx/vision_encoder_q4f16.onnx_data": 97614336,
}
PATCH = 16
POOL = 3
# Allowed vision budgets (soft tokens per image); fewer is faster and coarser.
TOKEN_BUDGETS = (70, 140, 280, 560, 1120)


def model_name(text_dtype: str, vision_dtype: str, image_tokens: int) -> str:
    """Identifies vectors that are comparable: same model files and preprocessing."""
    return f"{MODEL_ID}:{vision_dtype}+{text_dtype}:{image_tokens}"


def required_files(text_dtype: str, vision_dtype: str | None) -> list[str]:
    files = list(CONFIG_FILES)
    ts = FILE_SUFFIX[text_dtype]
    files += [f"onnx/model{ts}.onnx", f"onnx/model{ts}.onnx_data"]
    if vision_dtype:
        vs = FILE_SUFFIX[vision_dtype]
        files += [f"onnx/vision_encoder{vs}.onnx", f"onnx/vision_encoder{vs}.onnx_data"]
    return files


def missing_files(model_dir: Path, text_dtype: str, vision_dtype: str | None) -> list[str]:
    ts = FILE_SUFFIX[text_dtype]
    need = ["tokenizer.json", "config.json", f"onnx/model{ts}.onnx", f"onnx/model{ts}.onnx_data"]
    if vision_dtype:
        vs = FILE_SUFFIX[vision_dtype]
        need += [f"onnx/vision_encoder{vs}.onnx", f"onnx/vision_encoder{vs}.onnx_data"]
    return [f for f in need if not (model_dir / f).is_file()]


def target_size(height: int, width: int, max_tokens: int) -> tuple[int, int]:
    """Aspect-preserving size whose sides are multiples of 48 px with at most max_tokens*9 patches."""
    max_patches = max_tokens * POOL * POOL
    factor = math.sqrt(max_patches * PATCH * PATCH / (height * width))
    side = POOL * PATCH
    th = math.floor(factor * height / side) * side
    tw = math.floor(factor * width / side) * side
    max_side = (max_patches // (POOL * POOL)) * side
    if th == 0 and tw == 0:
        th = tw = side
    elif th == 0:
        th, tw = side, min((width // height) * side, max_side)
    elif tw == 0:
        tw, th = side, min((height // width) * side, max_side)
    return th, tw


def preprocess(im: Image.Image, max_tokens: int) -> tuple[np.ndarray, np.ndarray, int]:
    """PIL image -> (pixel_values [1,P,768], position_ids [1,P,2], soft token count)."""
    im = ImageOps.exif_transpose(im)
    if im.mode != "RGB":
        im = im.convert("RGB")
    th, tw = target_size(im.height, im.width, max_tokens)
    if (im.height, im.width) != (th, tw):
        if im.width > 2 * tw:  # cheap pre-shrink before the bicubic pass
            im = im.reduce(max(1, min(im.width // (2 * tw), im.height // (2 * th))))
        im = im.resize((tw, th), Image.Resampling.BICUBIC)
    arr = np.asarray(im, dtype=np.float32) * (1.0 / 255.0)  # H, W, C
    ph, pw = th // PATCH, tw // PATCH
    patches = arr.reshape(ph, PATCH, pw, PATCH, 3).transpose(0, 2, 1, 3, 4).reshape(ph * pw, PATCH * PATCH * 3)
    max_patches = max_tokens * POOL * POOL
    pixel_values = np.zeros((1, max_patches, PATCH * PATCH * 3), np.float32)
    pixel_values[0, : ph * pw] = patches
    pos = np.full((1, max_patches, 2), -1, np.int64)
    cols, rows = np.meshgrid(np.arange(pw), np.arange(ph), indexing="xy")
    pos[0, : ph * pw, 0] = cols.reshape(-1)
    pos[0, : ph * pw, 1] = rows.reshape(-1)
    return pixel_values, pos, (ph * pw) // (POOL * POOL)


class Embedder:
    """EmbeddingGemma 2 via onnxruntime. Load with vision=False for text queries only."""

    def __init__(
        self, model_dir: Path, text_dtype: str = "fp32", vision_dtype: str = "q8", threads: int = 2,
        vision: bool = True, image_tokens: int = 70,
    ):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        if image_tokens not in TOKEN_BUDGETS:
            raise ValueError(f"image_tokens must be one of {TOKEN_BUDGETS}")
        if text_dtype not in FILE_SUFFIX or vision_dtype not in FILE_SUFFIX:
            raise ValueError(f"dtype must be one of {', '.join(FILE_SUFFIX)}")
        self.model_dir = model_dir
        self.image_tokens = image_tokens
        self.name = model_name(text_dtype, vision_dtype, image_tokens)
        cfg = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
        self.image_token_id = cfg["image_token_id"]
        self.boi_token_id = cfg["boi_token_id"]
        self.eoi_token_id = cfg["eoi_token_id"]
        self.hidden = cfg.get("text_config", {}).get("hidden_size", 512)
        self.tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self.tokenizer.no_padding()
        self.tokenizer.enable_truncation(256)
        self.bos_id = self.tokenizer.token_to_id("<bos>")
        self.eos_id = self.tokenizer.token_to_id("<eos>")
        self.pad_id = self.tokenizer.token_to_id("<pad>") or 0

        so = ort.SessionOptions()
        so.intra_op_num_threads = threads
        so.inter_op_num_threads = 1
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        so.log_severity_level = 3
        opts = dict(sess_options=so, providers=["CPUExecutionProvider"])
        onnx = model_dir / "onnx"
        self.text = ort.InferenceSession(str(onnx / f"model{FILE_SUFFIX[text_dtype]}.onnx"), **opts)
        self.vision = (
            ort.InferenceSession(str(onnx / f"vision_encoder{FILE_SUFFIX[vision_dtype]}.onnx"), **opts) if vision else None
        )
        self._empty = np.zeros((0, self.hidden), np.float32)

    def _run_text(self, ids: np.ndarray, mask: np.ndarray, image_features: np.ndarray | None = None) -> np.ndarray:
        out = self.text.run(
            ["sentence_embedding"],
            {
                "input_ids": ids, "attention_mask": mask,
                "image_features": self._empty if image_features is None else image_features,
                "video_features": self._empty, "audio_features": self._empty,
            },
        )[0]
        return _normalize(out)

    def embed_queries(self, queries: list[str]) -> np.ndarray:
        """Search phrases -> (n, 768) unit vectors."""
        encs = self.tokenizer.encode_batch([QUERY_PREFIX + q.strip() for q in queries])
        n = max(len(e.ids) for e in encs)
        ids = np.full((len(encs), n), self.pad_id, np.int64)
        mask = np.zeros((len(encs), n), np.int64)
        for i, e in enumerate(encs):
            ids[i, : len(e.ids)] = e.ids
            mask[i, : len(e.ids)] = 1
        return self._run_text(ids, mask)

    def embed_image(self, im: Image.Image) -> np.ndarray:
        """Photo -> (768,) unit vector."""
        if self.vision is None:
            raise RuntimeError("Embedder was loaded without the vision encoder")
        pixel_values, pos, n = preprocess(im, self.image_tokens)
        feats = self.vision.run(["image_features"], {"pixel_values": pixel_values, "pixel_position_ids": pos})[0]
        feats = feats[:n].astype(np.float32, copy=False)
        ids = np.array([[self.bos_id, self.boi_token_id, *([self.image_token_id] * n), self.eoi_token_id, self.eos_id]], np.int64)
        return self._run_text(ids, np.ones_like(ids), feats)[0]

    def embed_path(self, path: Path) -> np.ndarray:
        with Image.open(path) as im:
            if im.format == "JPEG":
                side = int(math.sqrt(self.image_tokens * POOL * POOL) * PATCH * 2)
                im.draft("RGB", (side, side))
            return self.embed_image(im)


def _normalize(v: np.ndarray) -> np.ndarray:
    v = v.astype(np.float32, copy=False)
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-12)


# --- index storage --------------------------------------------------------------

PENDING_SQL = "embed_status = 0 AND hidden = 0"
# Synology thumbnails in order of preference: 640 px is plenty for the 70-token budget.
EMBED_THUMBS = ("SYNOPHOTO_THUMB_B.jpg", "SYNOPHOTO_THUMB_XL.jpg", "SYNOPHOTO_THUMB_L.jpg", "SYNOPHOTO_THUMB_M.jpg")


def configured_name(cfg) -> str:
    s = cfg.semantic
    return model_name(s.text_dtype, s.vision_dtype, s.image_tokens)


def is_enabled(cfg, conn=None) -> bool:
    """Whether semantic search is enabled: SQLite opt-in overrides the TOML default."""
    if conn is not None:
        val = db.get_meta(conn, "semantic_enabled")
        if val == "1":
            return True
        if val == "0":
            return False
    return bool(cfg.semantic.enabled)


def set_enabled(conn, enabled: bool) -> None:
    with db.tx(conn):
        db.set_meta(conn, "semantic_enabled", "1" if enabled else "0")


def models_installed(cfg) -> bool:
    s = cfg.semantic
    return not missing_files(cfg.embed_model_dir(), s.text_dtype, s.vision_dtype)


def worker_ready(cfg, conn=None) -> bool:
    """Semantic search is on and the photo-embedding model files are installed."""
    if not is_enabled(cfg, conn) or not models_installed(cfg):
        return False
    try:
        import tokenizers  # noqa: F401
    except ImportError:
        return False
    return True


def embed_source(path: Path, kind: str, root: Path | None = None) -> Path | None:
    """Image to embed: a Synology thumbnail (cheap to decode), else the original photo."""
    d = eadir(path)
    bound = root if root is not None else path.parent
    for name in EMBED_THUMBS:
        p = d / name
        if p.is_file() and _within(p, bound):
            return p
    return path if kind == "image" else None


def pending_count(conn) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM photos WHERE {PENDING_SQL}").fetchone()[0]


def bump_embed_gen(conn) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES ('embed_gen', '1') "
        "ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + 1"
    )


def sync_model(conn, name: str) -> None:
    """Vectors of another model or vision budget can't be compared: queue those photos again."""
    if db.get_meta(conn, "embed_model") == name:
        return
    with db.tx(conn):
        conn.execute("DELETE FROM embeddings WHERE model != ?", (name,))
        conn.execute(
            "UPDATE photos SET embed_status = 0 WHERE embed_status IN (1, 2) "
            "AND id NOT IN (SELECT photo_id FROM embeddings)"
        )
        db.set_meta(conn, "embed_model", name)
        bump_embed_gen(conn)
        db.bump_generation(conn)


def store_vector(conn, photo_id: int, size: int, mtime: float, model: str, vec: np.ndarray) -> bool:
    """Save a photo's vector unless the photo changed since it was read (call inside a transaction)."""
    cur = conn.execute(
        "UPDATE photos SET embed_status = 1 WHERE id = ? AND embed_status = 0 AND size = ? AND mtime = ?",
        (photo_id, size, mtime),
    )
    if not cur.rowcount:
        return False
    conn.execute(
        "INSERT OR REPLACE INTO embeddings (photo_id, model, vec) VALUES (?, ?, ?)",
        (photo_id, model, np.asarray(vec, np.float16).tobytes()),
    )
    return True


# --- background worker (NAS) ---------------------------------------------------------


def run_worker(cfg, once: bool = True) -> int:
    """Embed pending photos, newest first, until the queue is empty or OCR has work (OCR goes first)."""
    from .ocr import pending_count as ocr_pending
    from .spaces import discover_spaces

    s = cfg.semantic
    if hasattr(os, "nice") and s.nice:
        try:
            os.nice(s.nice)
        except OSError:
            pass
    stopping = False

    def _stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, _stop)
    spaces = {sp.id: sp for sp in discover_spaces(cfg)}
    emb = Embedder(cfg.embed_model_dir(), s.text_dtype, s.vision_dtype, s.threads, image_tokens=s.image_tokens)
    conn = db.connect(cfg.db_path)
    sync_model(conn, emb.name)
    done = 0
    try:
        while not stopping:
            if cfg.ocr.enabled and ocr_pending(conn):
                log.info("OCR has pending photos; embedding pauses")
                break
            rows = conn.execute(
                f"SELECT id, space, relpath, kind, size, mtime FROM photos WHERE {PENDING_SQL} "
                "ORDER BY taken_ts DESC LIMIT ?",
                (max(1, s.batch),),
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
                src = embed_source(path, row["kind"], root=space.root) if space and path is not None and path.is_file() else None
                t0 = time.monotonic()
                vec, status = None, (2 if src is None and row["kind"] == "image" else 3)
                if src is not None:
                    try:
                        vec = emb.embed_path(src)
                    except Exception as exc:
                        log.warning("Embedding failed for %s: %s", path, exc)
                        status = 2
                with db.tx(conn):
                    if vec is not None:
                        if store_vector(conn, row["id"], row["size"], row["mtime"], emb.name, vec):
                            bump_embed_gen(conn)
                            db.bump_generation(conn)
                    else:
                        conn.execute(
                            "UPDATE photos SET embed_status = ? WHERE id = ? AND embed_status = 0 AND size = ? AND mtime = ?",
                            (status, row["id"], row["size"], row["mtime"]),
                        )
                done += 1
                log.debug("Embedded %s in %.1fs", row["relpath"], time.monotonic() - t0)
    finally:
        conn.close()
    log.info("Embed worker processed %d photos", done)
    return done


# --- PC backfill: export thumbnails, import vectors -------------------------------------


def export_pending(cfg, out: BinaryIO, limit: int | None = None) -> int:
    """Write a tar stream: manifest.json (model settings + photo list) first, then one image per photo."""
    from .spaces import discover_spaces

    s = cfg.semantic
    name = configured_name(cfg)
    conn = db.connect(cfg.db_path)
    try:
        sync_model(conn, name)
        spaces = {sp.id: sp for sp in discover_spaces(cfg)}
        sql = f"SELECT id, space, relpath, kind, size, mtime FROM photos WHERE {PENDING_SQL} ORDER BY taken_ts DESC"
        rows = conn.execute(sql + (f" LIMIT {int(limit)}" if limit else "")).fetchall()
    finally:
        conn.close()
    items = []
    for row in rows:
        space = spaces.get(row["space"])
        path = space.resolve(row["relpath"]) if space else None
        src = embed_source(path, row["kind"], root=space.root) if space and path is not None and path.is_file() else None
        if src is not None:
            items.append({"id": row["id"], "size": row["size"], "mtime": row["mtime"],
                          "file": f"img/{row['id']}{src.suffix.lower()}", "src": src})
    manifest = {
        "model": name, "text_dtype": s.text_dtype, "vision_dtype": s.vision_dtype, "image_tokens": s.image_tokens,
        "items": [{k: v for k, v in it.items() if k != "src"} for it in items],
    }
    n = 0
    with tarfile.open(fileobj=out, mode="w|") as tar:
        data = json.dumps(manifest).encode()
        ti = tarfile.TarInfo("manifest.json")
        ti.size, ti.mtime = len(data), int(time.time())
        tar.addfile(ti, io.BytesIO(data))
        for it in items:
            try:
                tar.add(str(it["src"]), arcname=it["file"], recursive=False)
                n += 1
            except OSError as exc:
                log.warning("Cannot export %s: %s", it["src"], exc)
    return n


def import_vectors(cfg, fh: BinaryIO) -> tuple[int, int]:
    """Load vectors computed elsewhere (.npz: model, ids, sizes, mtimes, vecs). Returns (stored, skipped)."""
    data = np.load(io.BytesIO(fh.read()), allow_pickle=False)
    name = str(data["model"])
    if name != configured_name(cfg):
        raise ValueError(f"vectors were made with {name!r}, this NAS uses {configured_name(cfg)!r}")
    ids, sizes, mtimes, vecs = data["ids"], data["sizes"], data["mtimes"], data["vecs"]
    conn = db.connect(cfg.db_path)
    stored = 0
    try:
        sync_model(conn, name)
        with db.tx(conn):
            for pid, size, mtime, vec in zip(ids.tolist(), sizes.tolist(), mtimes.tolist(), vecs):
                stored += store_vector(conn, pid, size, mtime, name, _normalize(vec[None, :])[0])
            bump_embed_gen(conn)
            db.bump_generation(conn)
    finally:
        conn.close()
    return stored, len(ids) - stored


# --- query side (web server) --------------------------------------------------------

_LETTER = re.compile(r"[^\W\d_]")
_NOT_VISUAL = re.compile(
    r"^\s*(?:(?:img|dsc|dscn|dscf|pxl|vid|mvi|gopr)[ _-]?\d+|\d{4}(?:[-./]\d{1,2}){0,2})\s*$"
    r"|\.(?:jpe?g|heic|png|mov|mp4)\b",
    re.IGNORECASE,
)


_DATE_WORDS = frozenset([*MONTHS_EN, *(m[:3] for m in MONTHS_EN), *(w for forms in MONTHS_PL for w in forms)])


def looks_visual(q: str) -> bool:
    """Words worth a visual search; file names, dates and month names only make sense as keywords."""
    if len(_LETTER.findall(q)) < 3 or _NOT_VISUAL.search(q):
        return False
    words = [t for t in tokens(q) if not t.isdigit()]
    return bool(words) and not all(t in _DATE_WORDS for t in words)


class SemanticIndex:
    """All photo vectors in memory plus the text model for queries (loaded on first use)."""

    def __init__(self, cfg, pool, embedder_factory=None, is_enabled_fn: Callable[[], bool] | None = None):
        self.cfg = cfg
        self.pool = pool
        self.name = configured_name(cfg)
        self._factory = embedder_factory
        self._is_enabled = is_enabled_fn
        self._emb = None
        self._emb_lock = threading.Lock()
        self._last_used = 0.0
        self._ids = np.zeros(0, np.int64)
        self._spaces: tuple[str, ...] = ()
        self._mat = np.zeros((0, 768), np.float32)
        self._gen: str | None = None
        self._refresh_lock = threading.Lock()
        self._cache: OrderedDict[tuple[str, tuple[str, ...]], list[int]] = OrderedDict()
        self._reaper: threading.Thread | None = None

    def enabled(self) -> bool:
        if self._is_enabled is not None:
            return bool(self._is_enabled())
        return is_enabled(self.cfg, self.pool.get())

    def available(self) -> bool:
        if not self.enabled():
            return False
        if self._factory is not None:
            return True
        s = self.cfg.semantic
        if missing_files(self.cfg.embed_model_dir(), s.text_dtype, None):
            return False
        try:
            import tokenizers  # noqa: F401
        except ImportError:
            return False
        return True

    def unload(self) -> None:
        with self._emb_lock:
            self._emb = None
        with self._refresh_lock:
            self._ids = np.zeros(0, np.int64)
            self._spaces = ()
            self._mat = np.zeros((0, 768), np.float32)
            self._gen = None
            self._cache.clear()

    @property
    def loaded(self) -> bool:
        return self._emb is not None

    def vector_count(self, space_ids: set[str] | None = None) -> int:
        self._refresh()
        if space_ids is None:
            return len(self._ids)
        return sum(1 for sp in self._spaces if sp in space_ids)

    def _refresh(self) -> None:
        conn = self.pool.get()
        gen = f"{db.get_meta(conn, 'embed_gen', '0')}:{db.get_meta(conn, 'generation', '0')}"
        if gen == self._gen:
            return
        with self._refresh_lock:
            if gen == self._gen:
                return
            rows = conn.execute(
                "SELECT e.photo_id, p.space, e.vec FROM embeddings e "
                "JOIN photos p ON p.id = e.photo_id WHERE e.model = ? AND p.hidden = 0",
                (self.name,),
            ).fetchall()
            ids = np.fromiter((r[0] for r in rows), np.int64, len(rows))
            spaces = tuple(r[1] for r in rows)
            if rows:
                mat = np.frombuffer(b"".join(r[2] for r in rows), np.float16).reshape(len(rows), -1).astype(np.float32)
            else:
                mat = np.zeros((0, 768), np.float32)
            self._ids, self._spaces, self._mat, self._gen = ids, spaces, mat, gen
            self._cache.clear()

    def _embedder(self):
        with self._emb_lock:
            if self._emb is None:
                t0 = time.monotonic()
                if self._factory is not None:
                    self._emb = self._factory()
                else:
                    s = self.cfg.semantic
                    self._emb = Embedder(
                        self.cfg.embed_model_dir(), s.text_dtype, s.vision_dtype, s.threads,
                        vision=False, image_tokens=s.image_tokens,
                    )
                log.info("Semantic search model loaded in %.1fs", time.monotonic() - t0)
                if self._reaper is None:
                    self._reaper = threading.Thread(target=self._reap, name="semantic-unload", daemon=True)
                    self._reaper.start()
            self._last_used = time.monotonic()
            return self._emb

    def _reap(self) -> None:
        while True:
            time.sleep(60)
            idle = self.cfg.semantic.unload_after_minutes * 60
            with self._emb_lock:
                if self._emb is not None and idle > 0 and time.monotonic() - self._last_used > idle:
                    self._emb = None
                    log.info("Semantic search model unloaded (idle)")

    def warm(self) -> None:
        """Load the text model in the background (e.g. when someone opens the search tab)."""
        if self._emb is None and self.available() and self.vector_count():
            threading.Thread(target=self._safe_load, name="semantic-load", daemon=True).start()

    def _safe_load(self) -> None:
        try:
            self._embedder()
        except Exception:
            log.exception("Cannot load the semantic search model")

    def search(self, q: str | None, space_ids: set[str] | None = None) -> list[int] | None:
        """Ids of photos that look like the query, best first (None = no visual search for this query)."""
        q = (q or "").strip()
        if not q or not looks_visual(q) or not self.available():
            return None
        self._refresh()
        ids, spaces, mat = self._ids, self._spaces, self._mat
        scope = tuple(sorted(space_ids)) if space_ids is not None else ()
        if space_ids is not None:
            mask = np.fromiter((sp in space_ids for sp in spaces), bool, len(spaces))
            ids, mat = ids[mask], mat[mask]
        if len(ids) < 2:
            return None
        key = (" ".join(q.lower().split()), scope)
        hit = self._cache.get(key)
        if hit is not None:
            self._cache.move_to_end(key)
            return hit
        try:
            v = self._embedder().embed_queries([q])[0]
        except Exception:
            log.exception("Semantic query failed")
            return None
        sims = mat @ v
        s = self.cfg.semantic
        mu, sd, top = float(sims.mean()), float(sims.std()), float(sims.max())
        # For small libraries (N < 10), max possible z-score is sqrt(N-1) < 3.0; calibrate cleanly.
        eff_z = min(s.min_z, max(1.0, math.sqrt(len(ids) - 1) * 0.85))
        threshold = max(mu + eff_z * max(sd, 1e-6), top - s.window)
        idx = np.nonzero(sims >= threshold)[0]
        idx = idx[np.argsort(-sims[idx], kind="stable")][: max(1, s.max_results)]
        result = ids[idx].tolist()
        self._cache[key] = result
        while len(self._cache) > 64:
            self._cache.popitem(last=False)
        return result


# --- opt-in model downloader --------------------------------------------------------


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


class ModelInstaller:
    """Downloads EmbeddingGemma 2 ONNX files on demand into ``<data_dir>/models/embeddinggemma-2``."""

    def __init__(
        self,
        cfg,
        *,
        on_complete: Callable[[], None] | None = None,
        base_url: str = HF_BASE_URL,
        client_factory: Callable[[], httpx.Client] | None = None,
        expected_hashes: dict[str, str] | None = None,
        expected_sizes: dict[str, int] | None = None,
    ):
        self.cfg = cfg
        self._on_complete = on_complete
        self._base_url = base_url.rstrip("/") + "/"
        self._client_factory = client_factory or (
            lambda: httpx.Client(
                follow_redirects=True,
                timeout=httpx.Timeout(connect=15.0, read=15.0, write=15.0, pool=15.0),
                headers={"User-Agent": "PhotoAtlas/1.0"},
            )
        )
        if expected_hashes is not None:
            self._expected_hashes: dict[str, str] | None = expected_hashes
        elif client_factory is None:
            self._expected_hashes = HF_SHA256
        else:
            self._expected_hashes = None
        if expected_sizes is not None:
            self._expected_sizes: dict[str, int] | None = expected_sizes
        elif client_factory is None:
            self._expected_sizes = HF_SIZES
        else:
            self._expected_sizes = None
        self._op_lock = threading.Lock()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._active_client: httpx.Client | None = None
        self._cancel = threading.Event()
        self._state = "idle"  # "idle" | "downloading" | "error"
        self._downloaded = 0
        self._total = 0
        self._file = ""
        self._error: str | None = None

    @property
    def managed_dir(self) -> Path:
        return self.cfg.data_dir / "models" / MODEL_ID

    @property
    def target_dir(self) -> Path:
        if self.cfg.semantic.model_dir:
            return Path(self.cfg.semantic.model_dir)
        return self.managed_dir

    def _is_managed_dir(self, path: Path) -> bool:
        try:
            return path.resolve() == self.managed_dir.resolve()
        except OSError:
            return False

    def can_uninstall(self) -> bool:
        """True if the active model resides in the managed ``<data_dir>/models/embeddinggemma-2`` directory."""
        d = self.cfg.embed_model_dir()
        return self._is_managed_dir(d) and d.is_dir()

    def _verify_sha256(self, path: Path, rel: str) -> bool:
        if self._expected_hashes is None:
            return True
        expected = self._expected_hashes.get(rel)
        if not expected:
            raise ValueError(f"No verified SHA-256 checksum for {rel}")
        return _sha256_file(path) == expected.lower()

    def status(self) -> dict:
        with self._lock:
            return {
                "state": self._state,
                "downloaded": self._downloaded,
                "total": self._total,
                "file": self._file,
                "error": self._error,
            }

    def start(self) -> bool:
        """Start downloading missing model files in the background. Returns False if already running."""
        with self._op_lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._cancel.clear()
            with self._lock:
                self._state = "downloading"
                self._downloaded = 0
                self._total = 0
                self._file = ""
                self._error = None
            self._thread = threading.Thread(target=self._run, name="semantic-download", daemon=True)
            self._thread.start()
            return True

    def _cancel_locked(self) -> None:
        self._cancel.set()
        with self._lock:
            client = self._active_client
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=20)
        with self._lock:
            if self._state == "downloading":
                self._state = "idle"
                self._file = ""

    def cancel(self) -> None:
        with self._op_lock:
            self._cancel_locked()

    def uninstall(self) -> None:
        with self._op_lock:
            self._cancel_locked()
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("Model download is still stopping; try again")
            if not self._is_managed_dir(self.target_dir):
                raise ValueError("Refusing to remove a non-managed model directory")
            d = self.managed_dir
            if d.is_dir():
                shutil.rmtree(d)
            with self._lock:
                self._state = "idle"
                self._downloaded = 0
                self._total = 0
                self._file = ""
                self._error = None

    def _run(self) -> None:
        s = self.cfg.semantic
        dest_root = self.target_dir
        (dest_root / "onnx").mkdir(parents=True, exist_ok=True)
        files = required_files(s.text_dtype, s.vision_dtype)
        try:
            with self._client_factory() as client:
                with self._lock:
                    self._active_client = client
                try:
                    sizes: dict[str, int] = {}
                    for rel in files:
                        if self._cancel.is_set():
                            return
                        dest = dest_root / rel
                        if dest.is_file():
                            if self._verify_sha256(dest, rel):
                                sizes[rel] = dest.stat().st_size
                                continue
                            log.warning("Pre-existing model file %s failed SHA-256 verification; re-downloading", rel)
                            dest.unlink(missing_ok=True)
                        try:
                            r = client.head(self._base_url + rel)
                            sizes[rel] = int(r.headers.get("content-length") or 0)
                        except httpx.HTTPError:
                            sizes[rel] = 0
                    total = sum(sizes.values())
                    done_base = sum(sizes[rel] for rel in files if (dest_root / rel).is_file())
                    with self._lock:
                        self._total = total
                        self._downloaded = done_base

                    for rel in files:
                        if self._cancel.is_set():
                            return
                        dest = dest_root / rel
                        if dest.is_file():
                            continue
                        with self._lock:
                            self._file = Path(rel).name
                        done_base = self._download_one(client, rel, dest, done_base)
                        if self._cancel.is_set():
                            return
                finally:
                    with self._lock:
                        if self._active_client is client:
                            self._active_client = None

            with self._lock:
                self._state = "idle"
                self._file = ""
                self._error = None
                if self._total:
                    self._downloaded = self._total
            log.info("Semantic search model installed in %s", dest_root)
            if self._on_complete is not None:
                self._on_complete()
        except Exception as exc:
            if self._cancel.is_set():
                with self._lock:
                    self._state = "idle"
                    self._file = ""
                return
            log.warning("Semantic search model download failed: %s", exc)
            with self._lock:
                self._state = "error"
                self._file = ""
                self._error = str(exc)

    def _download_one(self, client: httpx.Client, rel: str, dest: Path, done_base: int) -> int:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        max_size = self._expected_sizes.get(rel) if self._expected_sizes is not None else None
        # If an interrupted .part file is already complete and verified, promote it directly.
        if tmp.is_file() and self._expected_hashes is not None:
            if max_size is not None and tmp.stat().st_size > max_size:
                tmp.unlink(missing_ok=True)
            elif self._verify_sha256(tmp, rel):
                size = tmp.stat().st_size
                tmp.replace(dest)
                return done_base + size

        for attempt in range(2):
            have = tmp.stat().st_size if tmp.is_file() else 0
            if max_size is not None and have >= max_size:
                tmp.unlink(missing_ok=True)
                have = 0
            headers = {"Range": f"bytes={have}-"} if have else {}
            with client.stream("GET", self._base_url + rel, headers=headers) as r:
                if have and r.status_code == 416 and attempt == 0:
                    tmp.unlink(missing_ok=True)
                    continue
                if have and r.status_code != 206:
                    have = 0
                r.raise_for_status()
                cl = int(r.headers.get("content-length") or 0)
                expected = have + cl if cl else 0
                if max_size is not None and expected and expected > max_size:
                    tmp.unlink(missing_ok=True)
                    raise ValueError(f"Download size for {rel} exceeds expected limit ({expected} > {max_size})")
                file_done = have
                with open(tmp, "ab" if have else "wb") as fh:
                    for chunk in r.iter_bytes(chunk_size=1 << 18):
                        if self._cancel.is_set():
                            return done_base + file_done
                        file_done += len(chunk)
                        if max_size is not None and file_done > max_size:
                            fh.close()
                            tmp.unlink(missing_ok=True)
                            raise ValueError(f"Download for {rel} exceeded expected size ({max_size} bytes)")
                        fh.write(chunk)
                        with self._lock:
                            self._downloaded = done_base + file_done
                            if self._total < self._downloaded:
                                self._total = self._downloaded
            if expected and file_done != expected:
                raise OSError(f"Incomplete download of {rel} ({file_done} of {expected} bytes)")
            if max_size is not None and file_done != max_size:
                tmp.unlink(missing_ok=True)
                raise ValueError(f"Unexpected size for {rel} ({file_done} != {max_size} bytes)")
            if not self._verify_sha256(tmp, rel):
                tmp.unlink(missing_ok=True)
                raise ValueError(f"SHA-256 checksum mismatch for {rel}")
            tmp.replace(dest)
            return done_base + file_done
        raise OSError(f"Failed to download {rel}")
