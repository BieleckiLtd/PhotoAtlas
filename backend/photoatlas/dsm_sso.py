"""Sign in with the visitor's DSM session ("DSM sign-in"), like Synology's own apps.

PhotoAtlas runs on its own port, so it can't see who is signed in to DSM. The package
therefore ships a small page in its DSM web folder (``ui/sso.html`` + ``ui/sso.cgi``,
served by DSM at ``/webman/3rdparty/<package>/``):

1. ``sso.html`` (DSM origin) asks DSM for the session's SynoToken and calls ``sso.cgi``.
2. ``sso.cgi`` runs as the package user. DSM's ``authenticate.cgi`` returns the signed-in
   DSM user for the visitor's cookie + SynoToken. We store a one-time ticket for that
   user in ``<data_dir>/sso/`` and answer with a PhotoAtlas URL carrying the ticket.
3. PhotoAtlas (``GET /api/auth/dsm``) takes the ticket (single use, 60 s) and starts a
   normal PhotoAtlas session for that user.

Other sites can't use this: without the SynoToken, which only DSM's own origin can
read, ``authenticate.cgi`` refuses, and the ticket only ever goes to PhotoAtlas.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

AUTHENTICATE_CGI = "/usr/syno/synoman/webman/modules/authenticate.cgi"
TICKET_TTL = 60  # seconds
_USERNAME = re.compile(r"^[^\s/\\:*?\"<>|]{1,64}$")


def _ticket_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "sso"


def _ticket_file(data_dir: Path, ticket: str) -> Path:
    return _ticket_dir(data_dir) / hashlib.sha256(ticket.encode("utf-8")).hexdigest()


def _sweep(folder: Path, now: float) -> None:
    try:
        for f in folder.iterdir():
            try:
                if now - f.stat().st_mtime > TICKET_TTL * 5:
                    f.unlink()
            except OSError:
                pass
    except OSError:
        pass


def issue_ticket(data_dir: Path, username: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    folder = _ticket_dir(data_dir)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    _sweep(folder, now)
    ticket = secrets.token_urlsafe(32)
    fd = os.open(_ticket_file(data_dir, ticket), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"user": username, "t": now}, fh)
    return ticket


def consume_ticket(data_dir: Path, ticket: str, now: float | None = None) -> str | None:
    """The DSM user a ticket was issued for, or None. A ticket works once, for 60 s."""
    if not ticket or len(ticket) > 200:
        return None
    now = time.time() if now is None else now
    path = _ticket_file(data_dir, ticket)
    taken = path.with_name(f"{path.name}.used.{os.getpid()}.{secrets.token_hex(4)}")
    try:
        os.replace(path, taken)  # atomic: a second request for the same ticket finds nothing
    except OSError:
        return None
    try:
        data = json.loads(taken.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    finally:
        try:
            taken.unlink()
        except OSError:
            pass
    user, issued = data.get("user"), data.get("t")
    if not isinstance(user, str) or not isinstance(issued, (int, float)):
        return None
    if not (-5 <= now - issued <= TICKET_TTL) or not _USERNAME.match(user):
        return None
    return user


def dsm_user(authenticate: str = AUTHENTICATE_CGI) -> str | None:
    """Signed-in DSM user of the current CGI request (cookie + X-SYNO-TOKEN), or None."""
    try:
        out = subprocess.run([authenticate], capture_output=True, text=True, timeout=10, env=os.environ.copy())
    except (OSError, subprocess.SubprocessError):
        return None
    user = out.stdout.strip()
    return user if out.returncode == 0 and _USERNAME.match(user) else None


def app_url(cfg, http_host: str) -> str:
    """Where PhotoAtlas is reached from the browser that is on DSM right now: same host, our port."""
    host = http_host.strip()
    if host.startswith("["):  # [IPv6]:port
        host = host[: host.find("]") + 1]
    else:
        host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    return f"http://{host or 'localhost'}:{cfg.server.port}"


def cgi_main(environ=None, out=None, authenticate: str = AUTHENTICATE_CGI) -> int:
    """sso.cgi: answer sso.html with {"url": ...} (a ticket URL, or the sign-in page)."""
    from .config import load_config

    env = os.environ if environ is None else environ
    out = out or sys.stdout
    cfg = load_config()
    base = app_url(cfg, env.get("HTTP_HOST", ""))
    result: dict = {"url": base + "/#/sso-failed"}
    if env.get("REQUEST_METHOD", "GET") != "POST":
        result["error"] = "method"
    elif cfg.auth.mode != "dsm" or not cfg.auth.dsm_sso:
        result["error"] = "disabled"
    else:
        user = dsm_user(authenticate)
        if user is None:
            result["error"] = "not_signed_in"
        else:
            result = {"url": f"{base}/api/auth/dsm?ticket={issue_ticket(cfg.data_dir, user.lower())}"}
    body = json.dumps(result)
    out.write("Content-Type: application/json\r\nCache-Control: no-store\r\n\r\n" + body)
    out.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(cgi_main())
