"""Command line entry point: ``python -m photoatlas <command>``."""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import sys
from pathlib import Path

from . import __version__
from .config import load_config


def setup_logging(level: str, logfile: Path | None = None) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if logfile is not None:
        logfile.parent.mkdir(parents=True, exist_ok=True)
        handlers = [logging.handlers.RotatingFileHandler(logfile, maxBytes=5_000_000, backupCount=3, encoding="utf-8")]
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )
    # Prevent third-party HTTP clients from logging internal request URLs at INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="photoatlas", description="PhotoAtlas photo map + OCR search")
    ap.add_argument("--config", help="path to photoatlas.toml")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_serve = sub.add_parser("serve", help="run the web server (+ background scanner and OCR)")
    p_serve.add_argument("--log-file", action="store_true", help="log to <data>/logs/photoatlas.log")
    sub.add_parser("scan", help="scan the library once and exit")
    sub.add_parser("ocr-worker", help="(internal) process the OCR queue and exit")
    sub.add_parser("embed-worker", help="(internal) compute semantic search vectors and exit")
    p_exp = sub.add_parser("backfill-export", help="write a batch of photos waiting for OCR / visual search as a tar stream to stdout")
    p_exp.add_argument("--limit", type=int, default=500)
    p_exp.add_argument("--only", choices=["ocr", "embed"], help="export for one queue only")
    p_exp.add_argument("--vectors", action="store_true", help="instead write all visual search vectors (.npz), for tuning")
    p_imp = sub.add_parser("backfill-import", help="store results computed on a PC (.npz file, or - for stdin)")
    p_imp.add_argument("file")
    p_ocr = sub.add_parser("ocr-test", help="OCR the given image files and print the text")
    p_ocr.add_argument("images", nargs="+")
    sub.add_parser("status", help="print index statistics")
    sub.add_parser("rebuild-fts", help="rebuild the search index from the photo table")
    p_geo = sub.add_parser("build-geonames", help="build geonames.sqlite from GeoNames dump files")
    p_geo.add_argument("--cities", required=True)
    p_geo.add_argument("--admin1", required=True)
    p_geo.add_argument("--countries", required=True)
    p_geo.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    if args.cmd == "build-geonames":
        from .geocode import build_geonames_db

        setup_logging("info")
        n = build_geonames_db(Path(args.cities), Path(args.admin1), Path(args.countries), Path(args.out))
        print(f"Wrote {n} places to {args.out}")
        return 0

    cfg = load_config(args.config)
    cfg.ensure_dirs()

    if args.cmd == "serve":
        import uvicorn

        from .api import create_app

        setup_logging(cfg.server.log_level, cfg.log_dir / "photoatlas.log" if args.log_file else None)
        app = create_app(cfg)
        uvicorn.run(
            app,
            host=cfg.server.host,
            port=cfg.server.port,
            proxy_headers=True,
            forwarded_allow_ips=",".join(cfg.server.trusted_proxies),
            log_level=cfg.server.log_level,
            access_log=False,
            server_header=False,
        )
        return 0

    from . import db

    db.init_db(cfg.db_path)

    if args.cmd == "scan":
        from .scanner import Scanner
        from .spaces import discover_spaces
        from .worker import load_geocoder

        setup_logging(cfg.server.log_level)
        spaces = discover_spaces(cfg)
        for s in spaces:
            print(f"space {s.id:<20} {s.root}")
        result = Scanner(cfg, load_geocoder(cfg)).scan(spaces)
        print(json.dumps(result, indent=2))
        return 0

    if args.cmd == "ocr-worker":
        from .ocr import run_worker

        setup_logging(cfg.server.log_level)
        run_worker(cfg)
        return 0

    if args.cmd == "embed-worker":
        from .embed import run_worker as run_embed

        setup_logging(cfg.server.log_level)
        run_embed(cfg)
        return 0

    if args.cmd == "backfill-export":
        from .backfill import export_pending

        setup_logging("warning")
        if args.vectors:
            from .backfill import export_vectors

            print(f"Exported {export_vectors(cfg, sys.stdout.buffer)} vectors", file=sys.stderr)
            return 0
        n = export_pending(cfg, sys.stdout.buffer, args.limit, ocr=args.only != "embed", embed=args.only != "ocr")
        print(f"Exported {n} photos", file=sys.stderr)
        return 0

    if args.cmd == "backfill-import":
        from .backfill import import_results

        setup_logging("warning")
        with (open(args.file, "rb") if args.file != "-" else sys.stdin.buffer) as fh:
            c = import_results(cfg, fh)
        print(
            f"Imported text for {c['ocr']} photos and {c['embed']} visual search vectors "
            f"({c['ocr_skipped'] + c['embed_skipped']} skipped: photo changed or already done)"
        )
        return 0

    if args.cmd == "ocr-test":
        from .ocr import main_ocr_test

        setup_logging("warning")
        main_ocr_test(cfg, args.images)
        return 0

    if args.cmd == "rebuild-fts":
        conn = db.connect(cfg.db_path)
        print(f"Indexed {db.rebuild_fts(conn)} photos")
        return 0

    if args.cmd == "status":
        conn = db.connect(cfg.db_path)
        rows = conn.execute(
            "SELECT space, COUNT(*), SUM(kind='image'), SUM(kind='video'), SUM(lat IS NOT NULL), "
            "SUM(ocr_status=1), SUM(ocr_status=0 AND kind='image'), SUM(hidden) FROM photos GROUP BY space"
        ).fetchall()
        print(f"{'space':<22}{'total':>8}{'images':>8}{'videos':>8}{'gps':>8}{'ocr ok':>8}{'ocr todo':>9}{'live':>6}")
        for r in rows:
            print(f"{r[0]:<22}" + "".join(f"{(v or 0):>8}" for v in r[1:7]) + f"{(r[7] or 0):>7}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
