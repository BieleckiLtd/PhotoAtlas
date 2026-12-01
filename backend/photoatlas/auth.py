"""Login with existing DSM accounts (incl. 2FA), app-owned session cookies, rate limiting.

DSM verifies the password and OTP code through its own ``SYNO.API.Auth``
web API; we log the temporary DSM session straight out again and issue our own
random session token (stored hashed). The photo folders are never accessed
with the user's DSM credentials.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from pathlib import Path

import httpx

from . import db
from .config import AuthConfig

log = logging.getLogger(__name__)

COOKIE_NAME = "pa_session"
_USERNAME_RE = re.compile(r"^[\w.\-@ ]{1,64}$", re.UNICODE)
_OTP_RE = re.compile(r"^\d{6,8}$")
_SYNOINFO_PATH = Path("/etc/synoinfo.conf")


class AuthError(Exception):
    """Login failure. ``code`` is shown to the client; ``counts`` = counts as a failed attempt."""

    def __init__(self, code: str, message: str, counts: bool = True, status: int = 401):
        super().__init__(message)
        self.code, self.message, self.counts, self.status = code, message, counts, status


# DSM SYNO.API.Auth error codes -> (our code, message, counts as failure)
_DSM_ERRORS = {
    400: ("invalid", "Incorrect username or password.", True),
    401: ("disabled", "This DSM account is disabled.", True),
    402: ("denied", "DSM denied permission for this account.", True),
    403: ("otp_required", "Enter the 2-factor authentication code.", False),
    404: ("otp_invalid", "Incorrect 2-factor authentication code.", True),
    406: ("otp_setup_required", "DSM requires 2-factor authentication to be set up first. Sign in to DSM once.", False),
    407: ("blocked", "DSM has blocked this IP address.", False),
    408: ("expired", "Your DSM password has expired. Change it in DSM first.", False),
    409: ("expired", "Your DSM password has expired. Change it in DSM first.", False),
    410: ("expired", "Your DSM password must be changed. Change it in DSM first.", False),
}


@dataclass
class LoginRequest:
    username: str
    password: str
    otp: str | None = None


def validate_request(req: LoginRequest) -> None:
    if not _USERNAME_RE.match(req.username or "") or not req.password or len(req.password) > 512:
        raise AuthError("invalid", "Incorrect username or password.")
    if req.otp is not None and req.otp != "" and not _OTP_RE.match(req.otp):
        raise AuthError("otp_invalid", "The code must be 6–8 digits.")


def dsm_web_ports(synoinfo: Path = _SYNOINFO_PATH) -> tuple[int, int, bool]:
    """DSM's web ports from ``/etc/synoinfo.conf``: ``(http_port, https_port, https_force)``."""
    http_port, https_port, https_force = 5000, 5001, False
    try:
        text = synoinfo.read_text(encoding="utf-8", errors="ignore")
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k == "admin_port" and v.isdigit():
                http_port = int(v)
            elif k == "secure_admin_port" and v.isdigit():
                https_port = int(v)
            elif k in ("https_force", "run_https_only") and v.lower() == "yes":
                https_force = True
    except OSError:
        pass
    return http_port, https_port, https_force


def detect_dsm_endpoints(synoinfo: Path = _SYNOINFO_PATH) -> list[tuple[str, bool]]:
    """Return candidate local DSM endpoints as ``(base_url, verify_tls)`` tuples.

    Reads ``/etc/synoinfo.conf`` when present on a Synology NAS so custom DSM ports
    and forced-HTTPS configurations work automatically without manual edits.
    """
    http_port, https_port, https_force = dsm_web_ports(synoinfo)
    http_ep = (f"http://127.0.0.1:{http_port}", True)
    # Loopback DSM HTTPS uses the NAS's certificate (issued for its hostname, not 127.0.0.1).
    https_ep = (f"https://127.0.0.1:{https_port}", False)
    return [https_ep, http_ep] if https_force else [http_ep, https_ep]


class DsmAuthenticator:
    def __init__(self, cfg: AuthConfig, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg
        self._transport = transport
        self._api_path: str | None = None
        raw = (cfg.dsm_url or "auto").strip()
        if raw.lower() == "auto":
            self._endpoints = detect_dsm_endpoints()
        else:
            self._endpoints = [(raw.rstrip("/"), cfg.dsm_verify_tls)]
        self._active: tuple[str, bool] = self._endpoints[0]

    def _client(self, base_url: str, verify: bool) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=base_url, timeout=20, verify=verify, transport=self._transport, trust_env=False
        )

    async def _auth_path(self, client: httpx.AsyncClient) -> str:
        if self._api_path:
            return self._api_path
        path = "entry.cgi"
        try:
            r = await client.get(
                "/webapi/query.cgi",
                params={"api": "SYNO.API.Info", "version": "1", "method": "query", "query": "SYNO.API.Auth"},
            )
            if r.status_code == 200:
                info = r.json().get("data", {}).get("SYNO.API.Auth", {})
                path = info.get("path") or path
        except Exception as exc:
            log.debug("SYNO.API.Info query failed, using entry.cgi: %s", exc)
        self._api_path = path
        return path

    async def _post_login(self, base_url: str, verify: bool, req: LoginRequest) -> tuple[dict, httpx.AsyncClient, str]:
        client = self._client(base_url, verify)
        try:
            path = await self._auth_path(client)
            form = {
                "api": "SYNO.API.Auth", "version": "6", "method": "login",
                "account": req.username, "passwd": req.password,
                "session": self.cfg.dsm_session_name, "format": "sid",
            }
            if req.otp:
                form["otp_code"] = req.otp
            r = await client.post(f"/webapi/{path}", data=form)
            if r.is_redirect or r.status_code >= 400:
                raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
            return r.json(), client, path
        except Exception:
            await client.aclose()
            raise

    async def verify(self, req: LoginRequest) -> str:
        candidates = [self._active] + [ep for ep in self._endpoints if ep != self._active]
        body = client = path = None
        last_exc: Exception | None = None
        for ep in candidates:
            try:
                body, client, path = await self._post_login(ep[0], ep[1], req)
                self._active = ep
                break
            except (httpx.HTTPError, ValueError) as exc:
                last_exc = exc
                self._api_path = None
        if body is None or client is None or path is None:
            log.error("DSM auth API unreachable (%s): %s", [e[0] for e in candidates], last_exc)
            raise AuthError("unavailable", "DSM sign-in service is unavailable.", counts=False, status=503)

        try:
            if body.get("success"):
                data = body.get("data")
                sid = data.get("sid") if isinstance(data, dict) else None
                if not isinstance(sid, str) or not sid.strip():
                    log.warning("DSM auth returned success without a session ID")
                    raise AuthError(
                        "unavailable", "DSM sign-in service returned an invalid response.", counts=False, status=503
                    )
                # We only needed the verification; end the temporary DSM session again
                # using POST form data so _sid never appears in URLs or logs.
                try:
                    await client.post(
                        f"/webapi/{path}",
                        data={"api": "SYNO.API.Auth", "version": "6", "method": "logout",
                              "session": self.cfg.dsm_session_name, "_sid": sid},
                    )
                except httpx.HTTPError:
                    pass
                return req.username
            code = body.get("error", {}).get("code")
            our, msg, counts = _DSM_ERRORS.get(code, ("invalid", "Sign-in failed.", True))
            if code not in _DSM_ERRORS:
                log.warning("Unexpected DSM auth error code %s", code)
            raise AuthError(our, msg, counts=counts)
        finally:
            await client.aclose()


class DevAuthenticator:
    """Local development only: users and passwords from ``[auth.dev_users]``."""

    def __init__(self, cfg: AuthConfig):
        self.users = cfg.dev_users

    async def verify(self, req: LoginRequest) -> str:
        expected = self.users.get(req.username.lower())
        if expected is None or not hmac.compare_digest(expected.encode(), req.password.encode()):
            raise AuthError("invalid", "Incorrect username or password.")
        return req.username


class RateLimiter:
    """Sliding-window failure counter per key (client IP and username)."""

    def __init__(self, max_failures: int, window_seconds: float, max_keys: int = 4096):
        self.max, self.window, self.max_keys = max_failures, window_seconds, max(1, max_keys)
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def _prune_key(self, key: str, now: float) -> deque[float] | None:
        q = self._hits.get(key)
        if q is None:
            return None
        cutoff = now - self.window
        while q and q[0] <= cutoff:
            q.popleft()
        if not q:
            self._hits.pop(key, None)
            return None
        return q

    def _prune_all(self, now: float) -> None:
        cutoff = now - self.window
        stale = []
        for k, q in self._hits.items():
            while q and q[0] <= cutoff:
                q.popleft()
            if not q:
                stale.append(k)
        for k in stale:
            self._hits.pop(k, None)

    def blocked(self, *keys: str) -> float:
        """Seconds until a blocked key frees up (0 = allowed)."""
        now = time.time()
        with self._lock:
            wait = 0.0
            for k in keys:
                q = self._prune_key(k, now)
                if q is not None and len(q) >= self.max:
                    wait = max(wait, q[0] + self.window - now)
            return wait

    def fail(self, *keys: str) -> None:
        now = time.time()
        with self._lock:
            for k in keys:
                q = self._prune_key(k, now)
                if q is None:
                    if len(self._hits) >= self.max_keys:
                        self._prune_all(now)
                    while len(self._hits) >= self.max_keys:
                        self._hits.popitem(last=False)
                    q = deque()
                    self._hits[k] = q
                else:
                    self._hits.move_to_end(k)
                q.append(now)

    def reset(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._hits.pop(k, None)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class SessionStore:
    def __init__(self, pool: db.ConnectionPool, days: int, max_days: int | None = None):
        self.pool = pool
        self.ttl = days * 86400
        self.max_ttl = (max_days if max_days is not None else days * 2) * 86400

    def create(self, username: str, ip: str | None, ua: str | None) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        conn = self.pool.get()
        with db.tx(conn):
            conn.execute(
                "INSERT INTO sessions (token_hash, username, created, expires, last_seen, ip, user_agent) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (_hash(token), username, now, now + min(self.ttl, self.max_ttl), now, ip, (ua or "")[:300]),
            )
            conn.execute("DELETE FROM sessions WHERE expires < ?", (now,))
        return token

    def get(self, token: str | None) -> str | None:
        if not token or len(token) > 128:
            return None
        conn = self.pool.get()
        row = conn.execute(
            "SELECT username, created, expires, last_seen FROM sessions WHERE token_hash = ?", (_hash(token),)
        ).fetchone()
        now = time.time()
        if row is None or row["expires"] < now or now >= row["created"] + self.max_ttl:
            return None
        if now - row["last_seen"] > 3600:  # sliding expiry capped by absolute lifetime, written at most hourly
            new_expires = min(now + self.ttl, row["created"] + self.max_ttl)
            try:
                with db.tx(conn):
                    conn.execute(
                        "UPDATE sessions SET last_seen = ?, expires = ? WHERE token_hash = ?",
                        (now, new_expires, _hash(token)),
                    )
            except sqlite3.OperationalError:
                pass
        return row["username"]

    def delete(self, token: str | None) -> None:
        if token:
            conn = self.pool.get()
            with db.tx(conn):
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash(token),))
