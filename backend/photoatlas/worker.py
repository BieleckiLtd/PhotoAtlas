"""Background supervisor: periodic incremental scans + the low-priority OCR and embedding processes."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time

from . import PACKAGE_DIR, db
from .config import Config
from .geocode import Geocoder
from .embed import pending_count as embed_pending
from .embed import worker_ready as embed_ready
from .ocr import is_enabled as ocr_enabled
from .ocr import pending_count
from .scanner import Scanner, ScanState
from .spaces import Space, discover_spaces

log = logging.getLogger(__name__)


def load_geocoder(cfg: Config) -> Geocoder | None:
    path = cfg.geonames_path()
    if path is None:
        log.warning("GeoNames database not found; place names disabled (run tools/fetch_geonames.py)")
        return None
    try:
        return Geocoder(path)
    except Exception as exc:
        log.warning("Cannot open GeoNames database %s: %s", path, exc)
        return None


class Supervisor:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.state = ScanState()
        self.geocoder = load_geocoder(cfg)
        self.scanner = Scanner(cfg, self.geocoder, self.state)
        self.spaces: list[Space] = discover_spaces(cfg)
        self._wake = threading.Event()
        self._stopping = False
        self._thread: threading.Thread | None = None
        self._ocr: subprocess.Popen | None = None
        self._ocr_failures = 0
        self._ocr_backoff_until = 0.0
        self._embed: subprocess.Popen | None = None
        self._embed_failures = 0
        self._embed_backoff_until = 0.0

    # ------------------------------------------------------------------
    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="supervisor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopping = True
        self.scanner.stop()
        self._wake.set()
        for proc in (self._ocr, self._embed):
            if proc and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
        if self._thread:
            self._thread.join(timeout=15)

    def request_scan(self) -> None:
        self._force_scan = True
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def stop_embed(self) -> None:
        proc = self._embed
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        self._embed = None
        self._embed_failures = 0
        self._embed_backoff_until = 0.0

    def stop_ocr(self) -> None:
        proc = self._ocr
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        self._ocr = None
        self._ocr_failures = 0
        self._ocr_backoff_until = 0.0

    def ocr_running(self) -> bool:
        return self._ocr is not None and self._ocr.poll() is None

    def embed_running(self) -> bool:
        return self._embed is not None and self._embed.poll() is None

    # ------------------------------------------------------------------
    _force_scan = False

    def _loop(self) -> None:
        interval = max(1, self.cfg.library.scan_interval_minutes) * 60
        next_scan = 0.0
        while not self._stopping:
            if self._force_scan or time.time() >= next_scan:
                self._force_scan = False
                self.spaces = discover_spaces(self.cfg)
                try:
                    self.scanner.scan(self.spaces)
                except Exception:
                    log.exception("Scan failed")
                next_scan = time.time() + interval
            try:
                self._manage_ocr()
            except Exception:
                log.exception("OCR supervision failed")
            try:
                self._manage_embed()
            except Exception:
                log.exception("Embedding supervision failed")
            self._wake.wait(timeout=max(1.0, min(60.0, next_scan - time.time())))
            self._wake.clear()

    def _manage_ocr(self) -> None:
        if self._stopping:
            return
        conn = db.connect(self.cfg.db_path)
        try:
            enabled = ocr_enabled(self.cfg, conn)
        finally:
            conn.close()
        if not enabled:
            if self.ocr_running():
                self.stop_ocr()
            return
        proc = self._ocr
        if proc is not None:
            if proc.poll() is None:
                return
            if proc.returncode != 0:
                self._ocr_failures += 1
                delay = min(3600, 60 * 2 ** min(self._ocr_failures, 6))
                self._ocr_backoff_until = time.time() + delay
                log.warning("OCR worker exited with %s; retrying in %ds", proc.returncode, delay)
            else:
                self._ocr_failures = 0
            self._ocr = None
        if time.time() < self._ocr_backoff_until:
            return
        conn = db.connect(self.cfg.db_path)
        try:
            pending = pending_count(conn)
        finally:
            conn.close()
        if pending:
            self._ocr = self._spawn("ocr-worker", "ocr.log")
            log.info("Started OCR worker (pid %s)", self._ocr.pid)

    def _manage_embed(self) -> None:
        """Semantic vectors for new photos; runs only while OCR has nothing to do."""
        if self._stopping:
            return
        conn = db.connect(self.cfg.db_path)
        try:
            ready = embed_ready(self.cfg, conn)
            if not ready:
                if self._embed is not None and self._embed.poll() is None:
                    self.stop_embed()
                return
            proc = self._embed
            if proc is not None:
                if proc.poll() is None:
                    return
                if proc.returncode != 0:
                    self._embed_failures += 1
                    delay = min(3600, 60 * 2 ** min(self._embed_failures, 6))
                    self._embed_backoff_until = time.time() + delay
                    log.warning("Embed worker exited with %s; retrying in %ds", proc.returncode, delay)
                else:
                    self._embed_failures = 0
                self._embed = None
            if time.time() < self._embed_backoff_until or self.ocr_running():
                return
            if ocr_enabled(self.cfg, conn) and pending_count(conn):
                return
            pending = embed_pending(conn)
        finally:
            conn.close()
        if pending:
            self._embed = self._spawn("embed-worker", "embed.log")
            log.info("Started embed worker (pid %s, %d photos pending)", self._embed.pid, pending)

    def _spawn(self, command: str, logname: str) -> subprocess.Popen:
        cmd = [sys.executable, "-m", "photoatlas"]
        if self.cfg.config_path:
            cmd += ["--config", str(self.cfg.config_path)]
        cmd.append(command)
        env = dict(os.environ)
        env["PHOTOATLAS_DATA"] = str(self.cfg.data_dir)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PACKAGE_DIR.parent), env.get("PYTHONPATH")]))
        kwargs: dict = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.BELOW_NORMAL_PRIORITY_CLASS
        self.cfg.log_dir.mkdir(parents=True, exist_ok=True)
        logf = open(self.cfg.log_dir / logname, "ab")
        try:
            return subprocess.Popen(
                cmd, env=env, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                cwd=str(PACKAGE_DIR.parent), **kwargs,
            )
        finally:
            logf.close()
