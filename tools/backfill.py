"""Work through the NAS's text recognition and visual search queues on this PC.

A small NAS needs weeks for an existing library; a desktop PC does it in hours. This
asks the NAS for a batch of waiting photos (``photoatlas backfill-export``), runs the
same models on all CPU cores here, and sends the results back
(``photoatlas backfill-import``), batch after batch until both queues are empty.
It is safe to stop at any time (Ctrl+C) and run again later.

    .venv\\Scripts\\python tools\\backfill.py --ssh <user>@<nas-ip>

The NAS user needs to run the two commands as the PhotoAtlas user without a password,
e.g. /etc/sudoers.d/photoatlas-backfill:

    <user> ALL=(PhotoAtlas) NOPASSWD: /var/packages/PhotoAtlas/target/bin/photoatlas backfill-export *, /var/packages/PhotoAtlas/target/bin/photoatlas backfill-import -

Models: OCR models from tools/fetch_ocr_models.py and the EmbeddingGemma 2 files from
tools/fetch_embed_models.py (q8 text + q8 vision, like the NAS default).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from photoatlas import RESOURCES_DIR  # noqa: E402

REMOTE_BIN = "/var/packages/PhotoAtlas/target/bin/photoatlas"

# --- worker processes ----------------------------------------------------------------

_ocr = None
_emb = None


def _init_worker(ocr_cfg: dict | None, ocr_models: str, embed_cfg: dict | None, embed_models: str) -> None:
    global _ocr, _emb
    import photoatlas.metadata  # noqa: F401  (registers HEIC support)
    from photoatlas.embed import Embedder
    from photoatlas.ocr import OcrEngine

    if ocr_cfg:
        _ocr = OcrEngine(Path(ocr_models), threads=1, min_score=ocr_cfg["min_score"], max_side=ocr_cfg["max_side"])
    if embed_cfg:
        _emb = Embedder(
            Path(embed_models), embed_cfg["text_dtype"], embed_cfg["vision_dtype"], threads=1,
            vision=True, image_tokens=embed_cfg["image_tokens"],
        )


def _work(item: dict, base: str) -> dict:
    from photoatlas.ocr import boxes_json

    out = {"item": item, "ocr": None, "vec": None, "errors": []}
    if item.get("ocr") and _ocr is not None:
        try:
            lines = _ocr.read_path(Path(base) / item["ocr"])
            out["ocr"] = {
                "text": "\n".join(ln.text for ln in lines) or None,
                "boxes": boxes_json([ln for ln in lines if len(ln.box) == 8]),
            }
        except Exception as exc:  # noqa: BLE001 - reported, photo stays queued on the NAS
            out["errors"].append(f"text {item['id']}: {exc}")
    if item.get("embed") and _emb is not None:
        try:
            out["vec"] = _emb.embed_path(Path(base) / item["embed"])
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"visual {item['id']}: {exc}")
    return out


# --- talking to the NAS ----------------------------------------------------------------


def nas_command(args, *cli: str) -> list[str]:
    if args.local_config:  # testing: a PhotoAtlas data dir on this PC
        return [sys.executable, "-m", "photoatlas", "--config", args.local_config, *cli]
    remote = f"{args.remote_bin} {' '.join(cli)}"
    if args.sudo_user:
        remote = f"sudo -n -u {args.sudo_user} {remote}"
    return ["ssh", "-o", "BatchMode=yes", args.ssh, remote]


def run_nas(args, cli: list[str], stdin=None, stdout=None) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(ROOT / "backend"))
    r = subprocess.run(nas_command(args, *cli), stdin=stdin, stdout=stdout or subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if r.returncode != 0:
        err = r.stderr.decode(errors="replace").strip()
        if "a password is required" in err or "not allowed" in err or "may not run sudo" in err:
            err += "\n\nThe NAS does not allow this yet; see the sudoers line at the top of tools/backfill.py."
        raise SystemExit(f"NAS command failed ({' '.join(cli)}):\n{err}")
    return r


def fmt_duration(sec: float) -> str:
    sec = int(sec)
    if sec < 90:
        return f"{sec}s"
    if sec < 5400:
        return f"{sec // 60}m"
    return f"{sec // 3600}h{(sec % 3600) // 60:02d}m"


def main() -> int:
    from photoatlas.backfill import read_export, write_results
    from photoatlas.embed import missing_files, model_name

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--ssh", help="NAS login, e.g. <user>@<nas-ip>")
    where.add_argument("--local-config", help="(testing) use a PhotoAtlas config on this PC instead of the NAS")
    ap.add_argument("--remote-bin", default=REMOTE_BIN, help="photoatlas command on the NAS")
    ap.add_argument("--sudo-user", default="PhotoAtlas", help="run it as this NAS user ('' = no sudo)")
    ap.add_argument("--batch", type=int, default=500, help="photos per round trip")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--only", choices=["ocr", "embed"], help="work on one queue only")
    ap.add_argument("--max-batches", type=int, default=0, help="stop after this many batches (0 = until done)")
    ap.add_argument("--ocr-models", default=str(RESOURCES_DIR / "models"))
    ap.add_argument("--embed-models", default=str(RESOURCES_DIR / "models" / "embeddinggemma-2"))
    ap.add_argument("--work-dir", default=None, help="temporary files (default: system temp)")
    args = ap.parse_args()

    work_root = Path(tempfile.mkdtemp(prefix="photoatlas-backfill-", dir=args.work_dir))
    pool = None
    pool_key = None
    failed: set[int] = set()
    started = time.monotonic()
    totals = {"ocr": 0, "embed": 0}
    batch_no = 0
    try:
        while not args.max_batches or batch_no < args.max_batches:
            batch_no += 1
            bdir = work_root / f"batch{batch_no}"
            bdir.mkdir()
            tar_path = bdir / "export.tar"
            cli = ["backfill-export", "--limit", str(args.batch)] + (["--only", args.only] if args.only else [])
            t0 = time.monotonic()
            with open(tar_path, "wb") as fh:
                run_nas(args, cli, stdout=fh)
            manifest = read_export(tar_path, bdir / "files")
            t_export = time.monotonic() - t0
            items = [it for it in manifest["items"] if it["id"] not in failed]
            pending = manifest["pending"]
            if batch_no == 1:
                print(f"NAS queue: text recognition {pending['ocr']:,} · visual search {pending['embed']:,} photos")
            if not items:
                print("Nothing left to do." if not manifest["items"] else "Only photos that failed here are left.")
                break

            ocr_cfg, embed_cfg = manifest["ocr"], manifest["embed"]
            if embed_cfg:
                if missing_files(Path(args.embed_models), embed_cfg["text_dtype"], embed_cfg["vision_dtype"]):
                    raise SystemExit(f"Visual search model files missing in {args.embed_models} (tools/fetch_embed_models.py)")
                local = model_name(embed_cfg["text_dtype"], embed_cfg["vision_dtype"], embed_cfg["image_tokens"])
                if local != embed_cfg["model"]:
                    raise SystemExit(f"Model mismatch: NAS uses {embed_cfg['model']}, this PC would make {local}")
            key = (repr(ocr_cfg), repr(embed_cfg))
            if pool is None or key != pool_key:
                if pool is not None:
                    pool.shutdown()
                print(f"Loading models in {args.workers} worker processes…")
                pool = ProcessPoolExecutor(
                    args.workers, initializer=_init_worker,
                    initargs=(ocr_cfg, args.ocr_models, embed_cfg, args.embed_models),
                )
                pool_key = key

            t1 = time.monotonic()
            ocr_results, vectors, errors = [], [], []
            base = str(bdir / "files")
            for res in pool.map(_work, items, [base] * len(items), chunksize=2):
                it = res["item"]
                if res["ocr"] is not None:
                    ocr_results.append({"id": it["id"], "size": it["size"], "mtime": it["mtime"], **res["ocr"]})
                if res["vec"] is not None:
                    vectors.append((it, res["vec"]))
                if res["errors"]:
                    errors += res["errors"]
                    failed.add(it["id"])
            t_work = time.monotonic() - t1

            res_path = bdir / "results.npz"
            with open(res_path, "wb") as fh:
                write_results(fh, ocr_results, embed_cfg["model"] if embed_cfg else None, vectors)
            with open(res_path, "rb") as fh:
                r = run_nas(args, ["backfill-import", "-"], stdin=fh)
            totals["ocr"] += len(ocr_results)
            totals["embed"] += len(vectors)
            for e in errors[:5]:
                print(f"  ! {e}")
            left_ocr = max(0, pending["ocr"] - len(ocr_results))
            left_emb = max(0, pending["embed"] - len(vectors))
            rate = (totals["ocr"] + totals["embed"]) / max(1e-6, time.monotonic() - started)
            eta = (left_ocr + left_emb) / rate if rate else 0
            print(
                f"Batch {batch_no}: {len(items)} photos — text {len(ocr_results)}, visual {len(vectors)}"
                f"{f', {len(errors)} failed' if errors else ''} · download {t_export:.0f}s, work {t_work:.0f}s · "
                f"left: text {left_ocr:,}, visual {left_emb:,} · about {fmt_duration(eta)} to go"
            )
            print(f"  NAS: {r.stdout.decode(errors='replace').strip()}")
            shutil.rmtree(bdir, ignore_errors=True)
            if not ocr_results and not vectors:
                print("Nothing in this batch could be done here; stopping.")
                break
    except KeyboardInterrupt:
        print("\nStopped. Finished batches are saved on the NAS; run again to continue.")
    finally:
        if pool is not None:
            pool.shutdown(cancel_futures=True)
        shutil.rmtree(work_root, ignore_errors=True)
    print(f"Done here: text for {totals['ocr']:,} photos, visual search for {totals['embed']:,} photos "
          f"in {fmt_duration(time.monotonic() - started)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
