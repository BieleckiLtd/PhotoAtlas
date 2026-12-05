"""HTTP API + static web UI."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import mimetypes
import sqlite3
import threading
from collections import Counter, OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from starlette.datastructures import MutableHeaders
from starlette.staticfiles import StaticFiles

from . import INSTALL_ROOT, STATIC_DIR, __version__, app_version, build_info, db
from .auth import (
    COOKIE_NAME, AuthError, DevAuthenticator, DsmAuthenticator, LoginRequest, RateLimiter,
    SessionStore, dsm_web_ports, validate_request,
)
from .dsm_sso import consume_ticket
from .config import Config
from .embed import ModelInstaller, SemanticIndex, is_enabled as semantic_is_enabled, models_installed, set_enabled as set_semantic_enabled
from .ocr import is_enabled as ocr_is_enabled, set_enabled as set_ocr_enabled
from .extensions import load_extensions
from .search import Filters, build_query, order_sql, parse_bbox
from .spaces import Space, group_members, unreadable_folders, visible_spaces
from .thumbs import RENDER_IMAGE_EXT, SIZES, WEB_IMAGE_EXT, full_view_jpeg, synology_film, thumb_for
from .worker import Supervisor

log = logging.getLogger(__name__)

for _ext, _type in {
    ".heic": "image/heic", ".heif": "image/heif", ".mov": "video/quicktime", ".m4v": "video/mp4",
    ".mp4": "video/mp4", ".webp": "image/webp", ".dng": "image/x-adobe-dng", ".3gp": "video/3gpp",
    ".mts": "video/mp2t", ".m2ts": "video/mp2t", ".mkv": "video/x-matroska", ".webmanifest": "application/manifest+json",
}.items():
    mimetypes.add_type(_type, _ext)

CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "PhotoAtlas"


@dataclass
class User:
    username: str
    spaces: list[Space]
    admin: bool

    @property
    def space_ids(self) -> set[str]:
        return {s.id for s in self.spaces}


class LoginBody(BaseModel):
    username: str = Field(max_length=128)
    password: str = Field(max_length=512)
    otp: str | None = Field(default=None, max_length=16)


class IdsBody(BaseModel):
    ids: list[int] = Field(max_length=100_000)


def summarize(rows) -> dict:
    """Count, date range and the most common place of some photo rows."""
    places: Counter = Counter()
    lo = hi = None
    count = 0
    for r in rows:
        count += 1
        t = r["taken_at"]
        if t:
            lo = t if lo is None or t < lo else lo
            hi = t if hi is None or t > hi else hi
        name = r["place_city"] or r["place_name"]
        if name or r["place_country"]:
            places[(name, r["place_country"])] += 1
    label = None
    if places:
        (name, country), _n = places.most_common(1)[0]
        distinct = len({p[0] or p[1] for p in places})
        label = ", ".join(x for x in (name, country) if x)
        if distinct > 1:
            label += f" +{distinct - 1}"
    return {"count": count, "place": label, "from": lo, "to": hi}


@dataclass
class AppContext:
    """Extension hook context passed to optional runtime extensions during ``create_app``."""

    app: FastAPI
    cfg: Config
    pool: db.ConnectionPool
    supervisor: Supervisor
    sessions: SessionStore
    csrf: Callable[[Request], None]
    cookie_secure: Callable[[Request], bool]
    client_ip: Callable[[Request], str]
    allowed: Callable[[str | None], bool]
    session_user: Callable[[Request], str | None]
    current_user: Callable[[Request], User]
    start_session: Callable[[str, Request, Response], None]
    photos_by_id: Callable[..., dict[int, sqlite3.Row]]
    send_thumb: Callable[..., FileResponse]
    send_original: Callable[..., FileResponse]
    send_video: Callable[..., FileResponse]
    config_providers: list[Callable[[], dict[str, Any]]] = field(default_factory=list)
    login_guards: list[Callable[[Request], Response | None]] = field(default_factory=list)
    kwargs: dict[str, Any] = field(default_factory=dict)


def place_of(row) -> dict | None:
    if not (row["place_name"] or row["place_city"] or row["place_country"]):
        return None
    parts = []
    for x in (row["place_name"], row["place_city"], row["place_country"]):
        if x and x not in parts:
            parts.append(x)
    return {
        "name": row["place_name"], "city": row["place_city"], "admin1": row["place_admin1"],
        "country": row["place_country"], "label": ", ".join(parts),
    }


def grid_item(r) -> dict:
    return {
        "id": r["id"], "kind": r["kind"], "t": r["taken_at"], "w": r["width"], "h": r["height"],
        "dur": r["duration"], "live": r["live_video_id"] is not None, "geo": r["lat"] is not None,
    }


# --- middleware -------------------------------------------------------------


def _tile_origins(tile_url: str) -> str:
    parts = urlsplit(tile_url.replace("{s}", "*"))
    return f"{parts.scheme}://{parts.netloc}" if parts.netloc else ""


class SecurityHeaders:
    def __init__(self, app, cfg: Config):
        self.app = app
        tiles = _tile_origins(cfg.server.tile_url)
        self.csp = (
            "default-src 'self'; "
            f"img-src 'self' data: blob: {tiles}; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; "
            "media-src 'self' blob:; worker-src 'self'; manifest-src 'self'; font-src 'self' data:; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                h.setdefault("Content-Security-Policy", self.csp)
                h.setdefault("X-Content-Type-Options", "nosniff")
                h.setdefault("X-Frame-Options", "DENY")
                h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
                h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(self)")
                if scope.get("scheme") == "https":
                    h.setdefault("Strict-Transport-Security", "max-age=31536000")
            await send(message)

        await self.app(scope, receive, send_wrapper)


class SPAStatic(StaticFiles):
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        norm = path.replace("\\", "/").lstrip("/")
        if norm.startswith("assets/"):
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif norm in ("sw.js", "build.json"):
            resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        else:
            resp.headers["Cache-Control"] = "no-cache, must-revalidate"
        return resp


# --- app factory --------------------------------------------------------------


def create_app(
    cfg: Config,
    start_background: bool = True,
    authenticator=None,
    semantic_embedder=None,
    semantic_installer: ModelInstaller | None = None,
    **ext_kwargs,
) -> FastAPI:
    cfg.ensure_dirs()
    db.init_db(cfg.db_path)
    pool = db.ConnectionPool(cfg.db_path)
    supervisor = Supervisor(cfg)
    sessions = SessionStore(pool, cfg.auth.session_days)
    window = cfg.auth.failure_window_minutes * 60
    ip_limiter = RateLimiter(cfg.auth.max_failures, window)
    user_limiter = RateLimiter(cfg.auth.max_failures * 2, window)
    login_locks: OrderedDict[str, asyncio.Lock] = OrderedDict()

    def _login_lock(key: str) -> asyncio.Lock:
        lock = login_locks.get(key)
        if lock is None:
            if len(login_locks) >= 2048:
                for k, lk in list(login_locks.items()):
                    if not lk.locked():
                        login_locks.pop(k, None)
                        if len(login_locks) < 1024:
                            break
            lock = asyncio.Lock()
            login_locks[key] = lock
        else:
            login_locks.move_to_end(key)
        return lock
    if authenticator is None:
        authenticator = DevAuthenticator(cfg.auth) if cfg.auth.mode == "dev" else DsmAuthenticator(cfg.auth)
    if cfg.auth.mode == "dev":
        log.warning("auth.mode = 'dev': DSM is NOT used for sign-in. Never expose this setup to the internet.")

    semantic = SemanticIndex(cfg, pool, embedder_factory=semantic_embedder)
    installer = semantic_installer or ModelInstaller(cfg, on_complete=supervisor.wake)
    semantic_admin_lock = threading.Lock()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_background:
            supervisor.start()
        yield
        installer.cancel()
        supervisor.stop()

    app = FastAPI(title="PhotoAtlas", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.cfg = cfg
    app.state.supervisor = supervisor
    app.state.pool = pool
    app.state.sessions = sessions
    app.state.semantic = semantic
    app.state.installer = installer
    app.add_middleware(SecurityHeaders, cfg=cfg)

    config_providers: list[Callable[[], dict[str, Any]]] = []
    login_guards: list[Callable[[Request], Response | None]] = []

    # --- helpers --------------------------------------------------------
    def conn():
        return pool.get()

    def client_ip(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    def csrf(request: Request) -> None:
        if request.headers.get(CSRF_HEADER) != CSRF_VALUE:
            raise HTTPException(403, "Missing CSRF header")

    def cookie_secure(request: Request) -> bool:
        mode = cfg.auth.cookie_secure
        return mode == "always" or (mode == "auto" and request.url.scheme == "https")

    def is_admin(username: str) -> bool:
        return username in cfg.auth.admins or (bool(cfg.auth.admin_group) and username in group_members(cfg.auth.admin_group))

    def allowed(username: str | None) -> bool:
        return bool(username) and not (cfg.auth.allowed_users and username not in cfg.auth.allowed_users)

    def session_user(request: Request) -> str | None:
        username = sessions.get(request.cookies.get(COOKIE_NAME))
        return username if allowed(username) else None

    def current_user(request: Request) -> User:
        username = session_user(request)
        if not username:
            raise HTTPException(401, "Not signed in")
        return User(username, visible_spaces(supervisor.spaces, username), is_admin(username))

    def filters(
        q: str | None = Query(None, max_length=300),
        space: str | None = None,
        date_from: str | None = Query(None, alias="from"),
        date_to: str | None = Query(None, alias="to"),
        kind: str | None = None,
        geo: str | None = None,
        bbox: str | None = None,
    ) -> Filters:
        try:
            return Filters(q=q, space=space, date_from=date_from, date_to=date_to, kind=kind, geo=geo, bbox=parse_bbox(bbox))
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    def query_for(f: Filters, user: User, visual: bool = True):
        sem_ids = semantic.search(f.q, space_ids=user.space_ids, cached_only=not visual) if f.q else None
        try:
            return build_query(f, user.spaces, semantic=sem_ids)
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    def photo_for(user: User, photo_id: int, allow_hidden: bool = False):
        row = conn().execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
        if row is None or row["space"] not in user.space_ids or (row["hidden"] and not allow_hidden):
            raise HTTPException(404, "Not found")
        space = next(s for s in user.spaces if s.id == row["space"])
        path = space.resolve(row["relpath"])
        return row, space, path

    def photos_by_id(user: User, ids: list[int], cols: str = "*") -> dict[int, sqlite3.Row]:
        """The user's visible photos among ``ids`` (missing / hidden ones are left out)."""
        space_ids = sorted(user.space_ids)
        out: dict[int, sqlite3.Row] = {}
        if not space_ids or not ids:
            return out
        sp = ",".join("?" * len(space_ids))
        c = conn()
        for i in range(0, len(ids), 400):
            chunk = ids[i : i + 400]
            for r in c.execute(
                f"SELECT id, {cols} FROM photos WHERE id IN ({','.join('?' * len(chunk))}) "
                f"AND space IN ({sp}) AND hidden = 0",
                [*chunk, *space_ids],
            ):
                out[r["id"]] = r
        return out

    def me_payload(user: User) -> dict:
        return {
            "username": user.username,
            "admin": user.admin,
            "spaces": [{"id": s.id, "label": s.label, "kind": s.kind} for s in user.spaces],
        }

    def etag_for(request: Request, user: User) -> str:
        c = conn()
        gen = db.get_meta(c, "generation", "0")
        egen = db.get_meta(c, "embed_gen", "0") if semantic.available() else "0"
        raw = f"{gen}|{egen}|{user.username}|{request.url.query}|{','.join(sorted(user.space_ids))}"
        return '"' + hashlib.sha1(raw.encode()).hexdigest()[:24] + '"'

    def semantic_status_payload(user: User) -> dict:
        q = build_query(Filters(), user.spaces)
        r = conn().execute(
            f"SELECT SUM(p.embed_status = 1), SUM(p.embed_status = 0), SUM(p.embed_status = 2) "
            f"FROM {q.from_sql} WHERE {q.where_sql}",
            q.params,
        ).fetchone()
        enabled = semantic_is_enabled(cfg, conn())
        installed = models_installed(cfg)
        vectors = semantic.vector_count(user.space_ids) if enabled and installed else 0
        return {
            "enabled": enabled,
            "installed": installed,
            "can_uninstall": installer.can_uninstall(),
            "ready": semantic.available() and vectors >= 2,
            "running": supervisor.embed_running(),
            "done": r[0] or 0,
            "pending": r[1] or 0,
            "failed": r[2] or 0,
            "vectors": vectors,
            "download": installer.status(),
        }

    # DSM sign-in page in the package's DSM web folder (only inside an installed .spk).
    dsm_sso_page = INSTALL_ROOT / "ui" / "sso.html"

    def dsm_sso_on() -> bool:
        return cfg.auth.mode == "dsm" and cfg.auth.dsm_sso and dsm_sso_page.is_file()

    def dsm_sso_url(request: Request) -> str | None:
        """DSM sign-in address for a browser that reaches PhotoAtlas directly (not via a proxy)."""
        if not dsm_sso_on() or "x-forwarded-for" in request.headers or "x-forwarded-host" in request.headers:
            return None
        host = request.url.hostname
        if not host:
            return None
        if ":" in host:
            host = f"[{host}]"
        http_port, https_port, https_force = dsm_web_ports()
        scheme, port = ("https", https_port) if https_force or request.url.scheme == "https" else ("http", http_port)
        return f"{scheme}://{host}:{port}/webman/3rdparty/{INSTALL_ROOT.name}/sso.html"

    def start_session(username: str, request: Request, resp: Response) -> None:
        token = sessions.create(username, client_ip(request), request.headers.get("user-agent"))
        resp.set_cookie(
            COOKIE_NAME, token, max_age=cfg.auth.session_days * 86400, httponly=True,
            secure=cookie_secure(request), samesite="lax", path="/",
        )

    # --- photo file helpers ---------------------------------------------
    def send_thumb(row, path, size: str, root: Path | None = None) -> FileResponse:
        if size not in SIZES:
            raise HTTPException(400, "Unknown size")
        if path is None:
            raise HTTPException(404, "Not found")
        thumb = thumb_for(cfg.cache_dir, row, path, size, root=root)
        return FileResponse(thumb, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    def send_original(row, path, download: bool, web: bool = False) -> FileResponse:
        if path is None or not path.is_file():
            raise HTTPException(404, "Not found")
        if web and not download and row["kind"] == "image":
            ext = (row["ext"] or path.suffix.lstrip(".")).lower()
            if ext not in WEB_IMAGE_EXT:
                if ext not in RENDER_IMAGE_EXT:
                    raise HTTPException(415, "Format cannot be rendered in the browser")
                rendered = full_view_jpeg(cfg.cache_dir, row["id"], row["mtime"], path)
                if rendered is None:
                    raise HTTPException(415, "Could not render image")
                return FileResponse(
                    rendered, media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=86400"},
                )
        return FileResponse(
            path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream",
            filename=row["filename"], content_disposition_type="attachment" if download else "inline",
            headers={"Cache-Control": "private, max-age=3600"},
        )

    def send_video(path, root: Path | None = None) -> FileResponse:
        if path is None or not path.is_file():
            raise HTTPException(404, "Not found")
        target = synology_film(path, root=root) or path
        return FileResponse(
            target, media_type=mimetypes.guess_type(target.name)[0] or "video/mp4",
            headers={"Cache-Control": "private, max-age=3600"},
        )

    # --- public ---------------------------------------------------------
    @app.get("/api/config")
    def get_config(request: Request):
        info = build_info()
        payload: dict[str, Any] = {
            "version": info["version"],
            "build": info["build"],
            "ui_build": info["ui_build"],
            "tile_url": cfg.server.tile_url,
            "tile_attribution": cfg.server.tile_attribution,
            "tile_max_zoom": cfg.server.tile_max_zoom,
            "auth_mode": cfg.auth.mode,
            "dsm_sso_url": dsm_sso_url(request),
            "semantic_ready": semantic.available() and semantic.vector_count() >= 2,
        }
        for provider in config_providers:
            payload.update(provider())
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.post("/api/auth/login")
    async def login(body: LoginBody, request: Request):
        csrf(request)
        for guard in login_guards:
            blocked_resp = guard(request)
            if blocked_resp is not None:
                return blocked_resp
        ip = client_ip(request)
        uname = body.username.strip()
        ip_key, user_key = f"ip:{ip}", f"user:{uname.lower()}"
        # Serialize concurrent attempts per IP and username (fixed lock order: ip -> user).
        async with _login_lock(ip_key), _login_lock(user_key):
            wait = max(ip_limiter.blocked(ip_key), user_limiter.blocked(user_key))
            if wait:
                return JSONResponse(
                    {"error": "rate_limited", "message": "Too many failed attempts. Try again later."},
                    status_code=429, headers={"Retry-After": str(int(wait) + 1)},
                )
            req = LoginRequest(uname, body.password, (body.otp or "").strip() or None)
            try:
                validate_request(req)
                await authenticator.verify(req)
                username = uname.lower()
                if cfg.auth.allowed_users and username not in cfg.auth.allowed_users:
                    raise AuthError("not_allowed", "This account is not allowed to use PhotoAtlas.", counts=False, status=403)
            except AuthError as exc:
                if exc.counts:
                    ip_limiter.fail(ip_key)
                    user_limiter.fail(user_key)
                    await asyncio.sleep(0.4)
                log.info("Login failed for %r from %s: %s", uname, ip, exc.code)
                return JSONResponse({"error": exc.code, "message": exc.message}, status_code=exc.status)
            user_limiter.reset(user_key)
        log.info("Login ok for %r from %s", username, ip)
        user = User(username, visible_spaces(supervisor.spaces, username), is_admin(username))
        resp = JSONResponse(me_payload(user))
        start_session(username, request, resp)
        return resp

    @app.get("/api/auth/dsm")
    def dsm_sign_in(request: Request, ticket: str = ""):
        """Finish DSM sign-in: a one-time ticket from the package's DSM page -> PhotoAtlas session."""
        for guard in login_guards:
            blocked_resp = guard(request)
            if blocked_resp is not None:
                return blocked_resp
        username = consume_ticket(cfg.data_dir, ticket) if dsm_sso_on() else None
        username = username.lower() if username else None
        if not allowed(username):
            log.info("DSM sign-in failed from %s", client_ip(request))
            return RedirectResponse("/#/sso-failed", status_code=303, headers={"Cache-Control": "no-store"})
        log.info("DSM sign-in ok for %r from %s", username, client_ip(request))
        resp = RedirectResponse("/", status_code=303, headers={"Cache-Control": "no-store"})
        start_session(username, request, resp)
        return resp

    @app.post("/api/auth/logout")
    def logout(request: Request):
        csrf(request)
        sessions.delete(request.cookies.get(COOKIE_NAME))
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE_NAME, path="/", secure=cookie_secure(request), httponly=True, samesite="lax")
        return resp

    # --- authenticated ----------------------------------------------------
    @app.get("/api/auth/me")
    def me(user: User = Depends(current_user)):
        return me_payload(user)

    @app.post("/api/search/warm")
    def warm_search(request: Request, user: User = Depends(current_user)):
        csrf(request)
        semantic.warm()
        return {"ready": semantic.available() and semantic.vector_count(user.space_ids) >= 2, "loaded": semantic.loaded}

    @app.get("/api/map/points")
    def map_points(request: Request, f: Filters = Depends(filters), user: User = Depends(current_user)):
        etag = etag_for(request, user)
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        f.geo = "with"
        f.bbox = None
        q = query_for(f, user)
        rows = conn().execute(
            f"SELECT p.id, p.lat, p.lon, p.taken_ts, p.kind FROM {q.from_sql} WHERE {q.where_sql}", q.params
        ).fetchall()
        points = [[r[0], round(r[1], 5), round(r[2], 5), r[3] or 0, 1 if r[4] == "video" else 0] for r in rows]
        body = json.dumps({"points": points}, separators=(",", ":"))
        return Response(body, media_type="application/json", headers={"ETag": etag, "Cache-Control": "private, no-cache"})

    @app.get("/api/photos")
    def list_photos(
        f: Filters = Depends(filters),
        user: User = Depends(current_user),
        sort: str = "date_desc",
        offset: int = Query(0, ge=0),
        limit: int = Query(200, ge=1, le=500),
        visual: bool = True,
    ):
        # visual=0: keyword matches right away (plus visual ones if the query was searched
        # recently); visual_pending says the full search would add photos that look like it.
        q = query_for(f, user, visual)
        pending = (
            not visual and semantic.would_search(f.q)
            and semantic.search(f.q, space_ids=user.space_ids, cached_only=True) is None
        )
        c = conn()
        rows = c.execute(
            f"SELECT p.id, p.kind, p.taken_at, p.width, p.height, p.duration, p.live_video_id, p.lat "
            f"FROM {q.from_sql} WHERE {q.where_sql} ORDER BY {order_sql(sort, q)} LIMIT ? OFFSET ?",
            [*q.params, limit, offset],
        ).fetchall()
        total = None
        if offset == 0:
            total = c.execute(f"SELECT COUNT(*) FROM {q.from_sql} WHERE {q.where_sql}", q.params).fetchone()[0]
        items = [grid_item(r) for r in rows]
        return {
            "total": total, "offset": offset, "items": items, "more": len(items) == limit, "mode": q.mode,
            "visual_pending": pending,
        }

    @app.get("/api/years")
    def years(user: User = Depends(current_user)):
        q = build_query(Filters(), user.spaces)
        rows = conn().execute(
            f"SELECT substr(p.taken_at, 1, 4) AS y, COUNT(*) FROM {q.from_sql} WHERE {q.where_sql} "
            "GROUP BY y ORDER BY y DESC",
            q.params,
        ).fetchall()
        return [{"year": r[0], "count": r[1]} for r in rows if r[0]]

    @app.post("/api/photos/summary")
    def summary(body: IdsBody, request: Request, user: User = Depends(current_user)):
        csrf(request)
        rows = photos_by_id(user, body.ids, "taken_at, place_name, place_city, place_country").values()
        return summarize(rows)

    @app.get("/api/photos/{photo_id}")
    def photo_detail(photo_id: int, user: User = Depends(current_user)):
        row, space, _path = photo_for(user, photo_id)
        boxes = None
        if row["ocr_boxes"]:
            try:
                parsed = json.loads(row["ocr_boxes"])
                if isinstance(parsed, list):
                    boxes = parsed
            except ValueError:
                boxes = None
        return {
            "id": row["id"], "kind": row["kind"],
            "space": {"id": space.id, "label": space.label, "kind": space.kind},
            "folder": row["folder"], "filename": row["filename"], "ext": row["ext"], "size": row["size"],
            "taken_at": row["taken_at"], "tz_offset": row["tz_offset"], "date_source": row["date_source"],
            "lat": row["lat"], "lon": row["lon"], "alt": row["alt"],
            "width": row["width"], "height": row["height"], "duration": row["duration"], "camera": row["camera"],
            "place": place_of(row), "ocr_status": row["ocr_status"], "ocr_text": row["ocr_text"],
            "ocr_boxes": boxes,
            "live": row["live_video_id"] is not None,
        }

    @app.get("/api/photos/{photo_id}/thumb")
    def photo_thumb(photo_id: int, size: str = "sm", user: User = Depends(current_user)):
        row, space, path = photo_for(user, photo_id)
        return send_thumb(row, path, size, root=space.root)

    @app.get("/api/photos/{photo_id}/original")
    def photo_original(photo_id: int, download: bool = False, web: bool = False, user: User = Depends(current_user)):
        row, _space, path = photo_for(user, photo_id)
        return send_original(row, path, download, web=web)

    @app.get("/api/photos/{photo_id}/video")
    def photo_video(photo_id: int, user: User = Depends(current_user)):
        row, space, path = photo_for(user, photo_id)
        if row["kind"] == "image":
            if row["live_video_id"] is None:
                raise HTTPException(404, "Not found")
            row, space, path = photo_for(user, row["live_video_id"], allow_hidden=True)
        return send_video(path, root=space.root)

    @app.get("/api/status")
    def status(user: User = Depends(current_user)):
        q = build_query(Filters(), user.spaces)
        r = conn().execute(
            f"SELECT COUNT(*), SUM(p.kind = 'image'), SUM(p.kind = 'video'), SUM(p.lat IS NOT NULL), "
            f"SUM(p.ocr_status = 1), SUM(p.ocr_status = 0 AND p.kind = 'image'), SUM(p.ocr_status = 2), "
            f"SUM(p.ocr_text IS NOT NULL) FROM {q.from_sql} WHERE {q.where_sql}",
            q.params,
        ).fetchone()
        last = db.get_meta(conn(), "last_scan")
        return {
            "version": app_version(),
            "total": r[0] or 0, "images": r[1] or 0, "videos": r[2] or 0, "with_location": r[3] or 0,
            "ocr_done": r[4] or 0, "ocr_pending": r[5] or 0, "ocr_failed": r[6] or 0, "with_text": r[7] or 0,
            "ocr_enabled": ocr_is_enabled(cfg, conn()), "ocr_running": supervisor.ocr_running(),
            "geocoder": supervisor.geocoder is not None,
            "last_scan": float(last) if last else None,
            "scan": supervisor.state.snapshot() if user.admin else {"running": supervisor.state.running},
            "semantic": semantic_status_payload(user),
            "unreadable": unreadable_folders(cfg, user.spaces, user.username),
        }

    @app.post("/api/admin/rescan", status_code=202)
    def rescan(request: Request, user: User = Depends(current_user)):
        csrf(request)
        if not user.admin:
            raise HTTPException(403, "Admins only")
        supervisor.request_scan()
        return {"ok": True}

    @app.post("/api/admin/ocr/{action}")
    def ocr_switch(action: str, request: Request, user: User = Depends(current_user)):
        """Turn text recognition on or off. Text already found stays searchable."""
        csrf(request)
        if not user.admin:
            raise HTTPException(403, "Admins only")
        if action not in ("enable", "disable"):
            raise HTTPException(404, "Not found")
        set_ocr_enabled(conn(), action == "enable")
        if action == "disable":
            supervisor.stop_ocr()
        supervisor.wake()  # visual search no longer waits for text recognition, or does again
        return {"enabled": action == "enable"}

    @app.post("/api/admin/semantic/enable")
    def semantic_enable(request: Request, user: User = Depends(current_user)):
        csrf(request)
        if not user.admin:
            raise HTTPException(403, "Admins only")
        with semantic_admin_lock:
            set_semantic_enabled(conn(), True)
            if not models_installed(cfg):
                installer.start()
            else:
                supervisor.wake()
        return semantic_status_payload(user)

    @app.post("/api/admin/semantic/disable")
    def semantic_disable(request: Request, user: User = Depends(current_user)):
        csrf(request)
        if not user.admin:
            raise HTTPException(403, "Admins only")
        with semantic_admin_lock:
            installer.cancel()
            set_semantic_enabled(conn(), False)
            supervisor.stop_embed()
            semantic.unload()
        return semantic_status_payload(user)

    @app.post("/api/admin/semantic/uninstall")
    def semantic_uninstall(request: Request, user: User = Depends(current_user)):
        csrf(request)
        if not user.admin:
            raise HTTPException(403, "Admins only")
        with semantic_admin_lock:
            if not installer.can_uninstall():
                raise HTTPException(400, "Model is not installed in the managed directory and cannot be uninstalled.")
            installer.cancel()
            set_semantic_enabled(conn(), False)
            supervisor.stop_embed()
            semantic.unload()
            try:
                installer.uninstall()
            except RuntimeError as exc:
                raise HTTPException(409, str(exc))
            except OSError as exc:
                raise HTTPException(500, f"Could not remove model files: {exc}")
            c = conn()
            with db.tx(c):
                c.execute("DELETE FROM embeddings")
                c.execute("UPDATE photos SET embed_status = 0")
                db.bump_generation(c)
        return semantic_status_payload(user)

    # --- optional runtime extensions -----------------------------------------
    ctx = AppContext(
        app=app, cfg=cfg, pool=pool, supervisor=supervisor, sessions=sessions,
        csrf=csrf, cookie_secure=cookie_secure, client_ip=client_ip, allowed=allowed,
        session_user=session_user, current_user=current_user, start_session=start_session,
        photos_by_id=photos_by_id, send_thumb=send_thumb, send_original=send_original,
        send_video=send_video, config_providers=config_providers, login_guards=login_guards,
        kwargs=ext_kwargs,
    )
    for ext in load_extensions():
        fn = getattr(ext, "setup_app", None)
        if callable(fn):
            fn(ctx)

    @app.get("/api/{rest:path}", include_in_schema=False)
    def api_not_found(rest: str):
        raise HTTPException(404, "Not found")

    # --- web UI ---------------------------------------------------------------
    if (STATIC_DIR / "index.html").is_file():
        app.mount("/", SPAStatic(directory=STATIC_DIR, html=True), name="static")
    else:
        @app.get("/", include_in_schema=False)
        def no_frontend():
            return HTMLResponse(
                "<h1>PhotoAtlas</h1><p>The web UI is not built. Run <code>npm run build</code> in "
                "<code>frontend/</code>.</p>"
            )

    return app
