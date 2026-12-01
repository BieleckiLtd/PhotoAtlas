"""Configuration: a TOML file plus a couple of environment overrides.

Lookup order for the config file: ``--config`` argument, ``$PHOTOATLAS_CONFIG``,
``<data_dir>/photoatlas.toml``. The data directory (index, cache, logs, secrets)
comes from ``$PHOTOATLAS_DATA``, the ``data_dir`` key, or ``./data``.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import RESOURCES_DIR
from .extensions import load_extensions

log = logging.getLogger(__name__)


@dataclass
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 8771
    # Requests from these addresses may set X-Forwarded-For / X-Forwarded-Proto
    # (the DSM reverse proxy connects from localhost).
    trusted_proxies: list[str] = field(default_factory=lambda: ["127.0.0.1", "::1"])
    tile_url: str = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
    tile_attribution: str = (
        '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    )
    tile_max_zoom: int = 19
    log_level: str = "info"


@dataclass
class LibraryConfig:
    # Shared space(s), e.g. the "photo" shared folder used by Synology Photos.
    shared_dirs: list[str] = field(default_factory=list)
    # Parent of the per-user home folders; personal space = <homes_dir>/<user>/<personal_subdir>.
    homes_dir: str = ""
    personal_subdir: str = "Photos"
    scan_interval_minutes: int = 30
    # IANA zone used to turn UTC video timestamps into local time ("" = system zone).
    timezone: str = ""
    exclude_dirs: list[str] = field(
        default_factory=lambda: ["@eaDir", "#recycle", "#snapshot", "@tmp", ".@__thumb", "@Recycle"]
    )


@dataclass
class AuthConfig:
    # "dsm": DSM username + password (+ 2FA code)
    # "dev": local testing only
    mode: str = "dsm"
    # "auto" detects DSM's local HTTP/HTTPS port from /etc/synoinfo.conf (default 5000/5001).
    dsm_url: str = "auto"
    dsm_verify_tls: bool = True
    dsm_session_name: str = "PhotoAtlas"
    # Opening PhotoAtlas from DSM signs you in with your DSM session (no password form).
    dsm_sso: bool = True
    session_days: int = 30
    allowed_users: list[str] = field(default_factory=list)  # empty = any DSM user
    admins: list[str] = field(default_factory=list)
    # Members of this local (DSM) group are admins too, e.g. "administrators".
    admin_group: str = ""
    dev_users: dict[str, str] = field(default_factory=dict)  # username -> password (dev mode)
    max_failures: int = 5
    failure_window_minutes: int = 15
    cookie_secure: str = "auto"  # "auto" | "always" | "never"


@dataclass
class OcrConfig:
    enabled: bool = True
    threads: int = 2
    min_score: float = 0.6
    max_side: int = 1600
    model_dir: str = ""
    nice: int = 19
    batch: int = 25


@dataclass
class SemanticConfig:
    """Optional search by meaning ("sunset", "dog") with EmbeddingGemma 2; see embed.py."""

    enabled: bool = False
    model_dir: str = ""  # default: <data_dir>/models/embeddinggemma-2 or resources/models/embeddinggemma-2
    text_dtype: str = "q8"  # q8 (~300 MB) or fp32 (~1 GB)
    vision_dtype: str = "q8"
    image_tokens: int = 70  # vision budget per photo: 70 | 140 | 280 (each step ~2x slower)
    threads: int = 2
    nice: int = 19
    batch: int = 10
    # A photo matches when its similarity is min_margin above the library's average for that
    # query, and within `window` of the best match. With EmbeddingGemma 2 most photos score
    # ~0.6 for any query; real matches stand 0.08-0.17 above that, unrelated ones rarely do.
    min_margin: float = 0.08
    window: float = 0.08
    max_results: int = 300
    unload_after_minutes: int = 30  # free the text model's memory when nobody searches


@dataclass
class GeocodeConfig:
    db_path: str = ""


@dataclass
class Config:
    data_dir: Path
    config_path: Path | None = None
    server: ServerConfig = field(default_factory=ServerConfig)
    library: LibraryConfig = field(default_factory=LibraryConfig)
    auth: AuthConfig = field(default_factory=AuthConfig)
    ocr: OcrConfig = field(default_factory=OcrConfig)
    semantic: SemanticConfig = field(default_factory=SemanticConfig)
    geocode: GeocodeConfig = field(default_factory=GeocodeConfig)
    raw: dict[str, Any] = field(default_factory=dict)
    ext: dict[str, Any] = field(default_factory=dict)

    # --- derived paths -------------------------------------------------
    @property
    def db_path(self) -> Path:
        return self.data_dir / "photoatlas.db"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    def ocr_model_dir(self) -> Path:
        if self.ocr.model_dir:
            return Path(self.ocr.model_dir)
        for cand in (self.data_dir / "models", RESOURCES_DIR / "models"):
            if cand.is_dir() and any(cand.glob("*.onnx")):
                return cand
        return RESOURCES_DIR / "models"

    def embed_model_dir(self) -> Path:
        if self.semantic.model_dir:
            return Path(self.semantic.model_dir)
        for cand in (self.data_dir / "models" / "embeddinggemma-2", RESOURCES_DIR / "models" / "embeddinggemma-2"):
            if cand.is_dir():
                return cand
        return self.data_dir / "models" / "embeddinggemma-2"

    def geonames_path(self) -> Path | None:
        cands = [Path(self.geocode.db_path)] if self.geocode.db_path else []
        cands += [self.data_dir / "geonames.sqlite", RESOURCES_DIR / "geonames.sqlite"]
        for cand in cands:
            if cand.is_file():
                return cand
        return None

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.cache_dir, self.log_dir):
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
            if os.name == "posix":
                try:
                    os.chmod(d, 0o700)
                except OSError:
                    pass


def _fill(cls: type, data: dict[str, Any], section: str, warn_unknown: bool = True):
    known = {f.name for f in dataclasses.fields(cls)}
    unknown = set(data) - known
    if unknown and warn_unknown:
        log.warning("Ignoring unknown config keys in [%s]: %s", section, ", ".join(sorted(unknown)))
    return cls(**{k: v for k, v in data.items() if k in known})


def load_config(path: str | os.PathLike | None = None) -> Config:
    env_data = os.environ.get("PHOTOATLAS_DATA")
    cfg_path = Path(path) if path else None
    if cfg_path is None and os.environ.get("PHOTOATLAS_CONFIG"):
        cfg_path = Path(os.environ["PHOTOATLAS_CONFIG"])
    if cfg_path is None and env_data and (Path(env_data) / "photoatlas.toml").is_file():
        cfg_path = Path(env_data) / "photoatlas.toml"

    raw: dict[str, Any] = {}
    if cfg_path is not None:
        with open(cfg_path, "rb") as fh:
            raw = tomllib.load(fh)

    if env_data:
        data_dir = Path(env_data)
    elif raw.get("data_dir"):
        data_dir = Path(raw["data_dir"])
        if not data_dir.is_absolute() and cfg_path is not None:
            data_dir = cfg_path.parent / data_dir
    else:
        data_dir = Path("data")

    exts = load_extensions()
    warn_unknown = not exts
    cfg = Config(
        data_dir=data_dir.resolve(),
        config_path=cfg_path.resolve() if cfg_path else None,
        server=_fill(ServerConfig, raw.get("server", {}), "server", warn_unknown),
        library=_fill(LibraryConfig, raw.get("library", {}), "library", warn_unknown),
        auth=_fill(AuthConfig, raw.get("auth", {}), "auth", warn_unknown),
        ocr=_fill(OcrConfig, raw.get("ocr", {}), "ocr", warn_unknown),
        semantic=_fill(SemanticConfig, raw.get("semantic", {}), "semantic", warn_unknown),
        geocode=_fill(GeocodeConfig, raw.get("geocode", {}), "geocode", warn_unknown),
        raw=raw,
    )
    # Relative library paths are relative to the config file.
    base = cfg_path.parent if cfg_path else Path.cwd()
    cfg.library.shared_dirs = [str((base / p).resolve()) for p in cfg.library.shared_dirs]
    if cfg.library.homes_dir:
        cfg.library.homes_dir = str((base / cfg.library.homes_dir).resolve())

    for ext in exts:
        fn = getattr(ext, "configure", None)
        if callable(fn):
            fn(cfg)

    valid_modes = {"dsm", "dev"} | ({"access"} if exts else set())
    if cfg.auth.mode not in valid_modes:
        raise ValueError(f"auth.mode must be one of {sorted(valid_modes)}, got {cfg.auth.mode!r}")
    cfg.auth.allowed_users = [u.lower() for u in cfg.auth.allowed_users]
    cfg.auth.admins = [u.lower() for u in cfg.auth.admins]
    cfg.auth.dev_users = {k.lower(): v for k, v in cfg.auth.dev_users.items()}
    return cfg
