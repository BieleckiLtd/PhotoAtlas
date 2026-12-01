"""DSM sign-in: one-time tickets from the package's DSM page become PhotoAtlas sessions."""

from __future__ import annotations

import io
import json

from fastapi.testclient import TestClient

from photoatlas import api as api_mod
from photoatlas import config as config_mod
from photoatlas import dsm_sso
from photoatlas.api import create_app


def test_ticket_works_once_and_expires(tmp_path):
    t = dsm_sso.issue_ticket(tmp_path, "alice", now=1000.0)
    assert dsm_sso.consume_ticket(tmp_path, t, now=1010.0) == "alice"
    assert dsm_sso.consume_ticket(tmp_path, t, now=1010.0) is None  # single use

    old = dsm_sso.issue_ticket(tmp_path, "alice", now=1000.0)
    assert dsm_sso.consume_ticket(tmp_path, old, now=1000.0 + dsm_sso.TICKET_TTL + 1) is None
    assert dsm_sso.consume_ticket(tmp_path, "made-up", now=1000.0) is None
    assert dsm_sso.consume_ticket(tmp_path, "", now=1000.0) is None


def test_app_url_uses_the_dsm_host_and_photoatlas_port(cfg):
    assert dsm_sso.app_url(cfg, "ds.local:5000") == "http://ds.local:8771"
    assert dsm_sso.app_url(cfg, "192.168.1.10") == "http://192.168.1.10:8771"
    assert dsm_sso.app_url(cfg, "[fe80::1]:5001") == "http://[fe80::1]:8771"


def _run_cgi(cfg, monkeypatch, method="POST", user="Alice"):
    monkeypatch.setattr(config_mod, "load_config", lambda *a, **k: cfg)
    monkeypatch.setattr(dsm_sso, "dsm_user", lambda *a, **k: user)
    out = io.StringIO()
    dsm_sso.cgi_main({"REQUEST_METHOD": method, "HTTP_HOST": "ds.local:5000"}, out)
    head, _, body = out.getvalue().partition("\r\n\r\n")
    assert "application/json" in head and "no-store" in head
    return json.loads(body)


def test_cgi_issues_a_ticket_only_for_a_signed_in_dsm_user(cfg, monkeypatch):
    cfg.auth.mode = "dsm"
    ok = _run_cgi(cfg, monkeypatch)
    assert ok["url"].startswith("http://ds.local:8771/api/auth/dsm?ticket=")
    ticket = ok["url"].split("ticket=", 1)[1]
    assert dsm_sso.consume_ticket(cfg.data_dir, ticket) == "alice"  # lower-cased

    for kwargs, error in (({"user": None}, "not_signed_in"), ({"method": "GET"}, "method")):
        res = _run_cgi(cfg, monkeypatch, **kwargs)
        assert res == {"url": "http://ds.local:8771/#/sso-failed", "error": error}

    cfg.auth.dsm_sso = False
    assert _run_cgi(cfg, monkeypatch)["error"] == "disabled"


def test_dsm_sign_in_endpoint(cfg, tmp_path, monkeypatch):
    cfg.auth.mode = "dsm"
    root = tmp_path / "PhotoAtlas"
    (root / "ui").mkdir(parents=True)
    (root / "ui" / "sso.html").write_text("<!doctype html>", encoding="utf-8")
    monkeypatch.setattr(api_mod, "INSTALL_ROOT", root)
    app = create_app(cfg, start_background=False)

    with TestClient(app, base_url="http://nas.local:8771") as c:
        conf = c.get("/api/config").json()
        assert conf["dsm_sso_url"] == "http://nas.local:5000/webman/3rdparty/PhotoAtlas/sso.html"
        # Through a reverse proxy the DSM port isn't reachable at that host: no DSM sign-in.
        assert c.get("/api/config", headers={"X-Forwarded-For": "203.0.113.5"}).json()["dsm_sso_url"] is None

        ticket = dsm_sso.issue_ticket(cfg.data_dir, "alice")
        r = c.get(f"/api/auth/dsm?ticket={ticket}", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/"
        assert c.get("/api/auth/me").json()["username"] == "alice"

        c.cookies.clear()
        again = c.get(f"/api/auth/dsm?ticket={ticket}", follow_redirects=False)
        assert again.headers["location"] == "/#/sso-failed"
        assert c.get("/api/auth/me").status_code == 401


def test_no_dsm_sign_in_outside_a_package_or_when_switched_off(cfg, tmp_path, monkeypatch):
    cfg.auth.mode = "dsm"
    monkeypatch.setattr(api_mod, "INSTALL_ROOT", tmp_path / "no-package")
    app = create_app(cfg, start_background=False)
    with TestClient(app) as c:
        assert c.get("/api/config").json()["dsm_sso_url"] is None
        ticket = dsm_sso.issue_ticket(cfg.data_dir, "alice")
        assert c.get(f"/api/auth/dsm?ticket={ticket}", follow_redirects=False).headers["location"] == "/#/sso-failed"
