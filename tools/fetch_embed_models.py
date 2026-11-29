"""Download the EmbeddingGemma 2 ONNX model (text + vision encoders) for semantic search.

    python tools/fetch_embed_models.py              # q8 (~540 MB), default opt-in precision
    python tools/fetch_embed_models.py --dtype fp32 # reference precision (~1.8 GB)

Files land in resources/models/embeddinggemma-2/ with the same layout as the
Hugging Face repo (onnx-community/embeddinggemma-2-ONNX, Apache-2.0). The audio
encoder is not needed and not downloaded.

The public .spk does NOT bundle these weights; NAS admins opt in via the status
Settings tab to download them on demand. Use this script for local development, PC
backfill (tools/backfill.py), or pre-staging weights offline.
"""

from __future__ import annotations

import argparse
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "onnx-community/embeddinggemma-2-ONNX"
DEFAULT_REVISION = "daa72c51243991dfcaf9f9137d2c573d8f7790c0"
CONFIG_FILES = ["config.json", "processor_config.json", "tokenizer.json", "tokenizer_config.json"]
# our name -> file suffix in the repo's onnx/ folder
DTYPES = {"fp32": "", "fp16": "_fp16", "q8": "_quantized", "q4": "_q4", "q4f16": "_q4f16"}


def _fetch(url: str, dest: Path) -> None:
    """One attempt; resumes a partial .part file with a Range request."""
    tmp = dest.with_suffix(dest.suffix + ".part")
    have = tmp.stat().st_size if tmp.is_file() else 0
    headers = {"User-Agent": "PhotoAtlas-build/1.0"}
    if have:
        headers["Range"] = f"bytes={have}-"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as r:
        if have and r.status != 206:
            have = 0  # server ignored the range: start over
        total = have + int(r.headers.get("Content-Length") or 0)
        if not have and dest.is_file() and dest.stat().st_size == total:
            print(f"  {dest.name}: up to date")
            return
        done, t0, last = have, time.monotonic(), 0.0
        with open(tmp, "ab" if have else "wb") as fh:
            while chunk := r.read(1 << 20):
                fh.write(chunk)
                done += len(chunk)
                now = time.monotonic()
                if now - last > 5:
                    last = now
                    print(f"  {dest.name}: {done / 1e6:8.1f} / {total / 1e6:.1f} MB", flush=True)
    if total and done != total:
        raise OSError(f"incomplete download ({done} of {total} bytes)")
    tmp.replace(dest)
    print(f"  {dest.name}: {done / 1e6:.1f} MB in {time.monotonic() - t0:.0f}s")


def download(url: str, dest: Path, attempts: int = 6) -> None:
    for n in range(1, attempts + 1):
        try:
            return _fetch(url, dest)
        except OSError as exc:  # URLError, RemoteDisconnected, timeouts
            if n == attempts:
                raise
            print(f"  {dest.name}: {exc} — retrying ({n}/{attempts - 1})", flush=True)
            time.sleep(min(30, 2**n))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dtype", choices=sorted(DTYPES), default="q8")
    ap.add_argument("--revision", default=DEFAULT_REVISION)
    ap.add_argument("--out", default=str(ROOT / "resources" / "models" / "embeddinggemma-2"))
    args = ap.parse_args()

    out = Path(args.out)
    (out / "onnx").mkdir(parents=True, exist_ok=True)
    base = f"https://huggingface.co/{REPO}/resolve/{args.revision}/"
    suffix = DTYPES[args.dtype]
    files = list(CONFIG_FILES)
    for name in ("model", "vision_encoder"):
        files += [f"onnx/{name}{suffix}.onnx", f"onnx/{name}{suffix}.onnx_data"]
    print(f"Downloading {REPO} ({args.dtype}) into {out}")
    for f in files:
        download(base + f, out / f)


if __name__ == "__main__":
    sys.exit(main())
