"""NAS deployment behaviour: local HTTP/HTTPS cookies, DSM port auto-detection, admin group, homes discovery."""

from __future__ import annotations

import os

import httpx
import pytest
from fastapi.testclient import TestClient

from photoatlas import api as api_mod
from photoatlas import spaces as spaces_mod
from photoatlas.api import create_app
from photoatlas.auth import DsmAuthenticator, LoginRequest, detect_dsm_endpoints
from photoatlas.config import AuthConfig
from photoatlas.spaces import discover_spaces

H = {"X-Requested-With": "PhotoAtlas"}


def test_local_http_and_proxy_https_cookies(cfg):
    cfg.auth.cookie_secure = "auto"
    app = create_app(cfg, start_background=False)

    with TestClient(app, base_url="http://192.168.1.10:8771", client=("192.168.1.50", 5555)) as lan:
        r = lan.post("/api/auth/login", json={"username": "alice", "password": "alice-pw"}, headers=H)
        assert r.status_code == 200
        assert "strict-transport-security" not in r.headers
        assert "; secure" not in r.headers["set-cookie"].lower()

    with TestClient(app, base_url="https://nas.local", client=("10.0.0.50", 5555)) as tls:
        r = tls.post("/api/auth/login", json={"username": "alice", "password": "alice-pw"}, headers=H)
        assert r.status_code == 200
        assert "strict-transport-security" in r.headers
        assert "; secure" in r.headers["set-cookie"].lower()


def test_detect_dsm_endpoints_reads_synoinfo(tmp_path):
    conf = tmp_path / "synoinfo.conf"
    conf.write_text('admin_port="5050"\nsecure_admin_port="5051"\nhttps_force="yes"\n', encoding="utf-8")
    eps = detect_dsm_endpoints(conf)
    assert eps == [("https://127.0.0.1:5051", False), ("http://127.0.0.1:5050", True)]

    conf.write_text('admin_port="5000"\nsecure_admin_port="5001"\nhttps_force="no"\n', encoding="utf-8")
    eps2 = detect_dsm_endpoints(conf)
    assert eps2 == [("http://127.0.0.1:5000", True), ("https://127.0.0.1:5001", False)]


@pytest.mark.anyio
async def test_dsm_auth_falls_back_to_https_on_redirect():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        if req.url.scheme == "http":
            return httpx.Response(302, headers={"Location": "https://127.0.0.1:5001/webapi/entry.cgi"})
        if "query.cgi" in req.url.path:
            return httpx.Response(200, json={"success": True, "data": {"SYNO.API.Auth": {"path": "entry.cgi"}}})
        if req.method == "POST":
            return httpx.Response(200, json={"success": True, "data": {"sid": "s1"}})
        return httpx.Response(200, json={"success": True})

    auth = DsmAuthenticator(AuthConfig(dsm_url="auto"), transport=httpx.MockTransport(handler))
    user = await auth.verify(LoginRequest("alice", "pw"))
    assert user == "alice"
    assert any(u.startswith("https://127.0.0.1:5001/") for u in seen)


def test_admin_group_members_are_admins(cfg, monkeypatch):
    cfg.auth.admins = []
    cfg.auth.admin_group = "administrators"
    monkeypatch.setattr(api_mod, "group_members", lambda g: {"bob"} if g == "administrators" else set())
    app = create_app(cfg, start_background=False)
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json={"username": "bob", "password": "bob-pw"}, headers=H)
        assert r.json()["admin"] is True
        c.post("/api/auth/logout", headers=H)
        r = c.post("/api/auth/login", json={"username": "alice", "password": "alice-pw"}, headers=H)
        assert r.json()["admin"] is False


def test_homes_discovered_from_user_db_when_not_listable(cfg, library, monkeypatch):
    homes = os.path.normcase(str(library / "homes"))
    real_scandir = os.scandir

    def scandir(path="."):
        if os.path.normcase(str(path)) == homes:
            raise PermissionError(13, "Permission denied", str(path))
        return real_scandir(path)

    monkeypatch.setattr(spaces_mod.os, "scandir", scandir)
    monkeypatch.setattr(spaces_mod, "_local_users", lambda: ["Alice", "carol", "nobody"])
    ids = {s.id for s in discover_spaces(cfg)}
    assert ids == {"shared", "home:alice"}  # bob isn't a known user; carol has no Photos

    monkeypatch.setattr(spaces_mod.os, "scandir", real_scandir)
    ids = {s.id for s in discover_spaces(cfg)}
    assert ids == {"shared", "home:alice", "home:bob"}  # no duplicate for "Alice"


def test_folders_without_read_permission_are_reported(cfg, library, monkeypatch):
    shared = os.path.normcase(str(library / "photo"))
    alice_photos = os.path.normcase(str(library / "homes" / "alice" / "Photos"))
    real_scandir, real_stat = os.scandir, os.stat

    def scandir(path="."):
        if os.path.normcase(str(path)) == shared:
            raise PermissionError(13, "Permission denied", str(path))
        return real_scandir(path)

    def stat(path, *a, **kw):
        if os.path.normcase(str(path)) == alice_photos:
            raise PermissionError(13, "Permission denied", str(path))
        return real_stat(path, *a, **kw)

    monkeypatch.setattr(spaces_mod.os, "scandir", scandir)
    spaces = discover_spaces(cfg)
    alice = spaces_mod.visible_spaces(spaces, "alice")
    assert [f["path"] for f in spaces_mod.unreadable_folders(cfg, alice, "alice")] == [str(library / "photo")]

    # alice's home folder can't even be entered, so her Photos never became a space
    monkeypatch.setattr(spaces_mod.os, "scandir", real_scandir)
    monkeypatch.setattr(os, "stat", stat)
    shared_only = [s for s in alice if s.kind == "shared"]
    found = spaces_mod.unreadable_folders(cfg, shared_only, "alice")
    assert found == [{"label": "Personal", "path": str(library / "homes" / "alice" / "Photos"), "kind": "personal"}]
    assert spaces_mod.unreadable_folders(cfg, shared_only, "carol") == []  # no Photos folder at all


def test_empty_shared_dir_is_ignored(cfg):
    cfg.library.shared_dirs = [""]
    assert all(s.kind == "personal" for s in discover_spaces(cfg))


def test_build_info_and_update_cache_headers(cfg, tmp_path, monkeypatch):
    import photoatlas

    static = tmp_path / "static"
    assets = static / "assets"
    assets.mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><html><body>v1</body></html>", encoding="utf-8")
    (static / "sw.js").write_text("const BUILD = 'aaa111';", encoding="utf-8")
    (static / "build.json").write_text('{"ui_build":"aaa111"}', encoding="utf-8")
    (assets / "app-1234.js").write_text("console.log(1);", encoding="utf-8")

    monkeypatch.setattr(photoatlas, "STATIC_DIR", static)
    monkeypatch.setattr(api_mod, "STATIC_DIR", static)
    monkeypatch.setattr(photoatlas, "_build_cache", None)

    app = create_app(cfg, start_background=False)
    with TestClient(app) as c:
        r1 = c.get("/api/config")
        assert r1.status_code == 200
        assert "no-store" in r1.headers["cache-control"]
        b1 = r1.json()
        assert b1["ui_build"] == "aaa111" and b1["build"]

        # Unchanged files -> identical build id (no false update prompt after restart).
        assert c.get("/api/config").json()["build"] == b1["build"]

        # Cache headers ensure sw.js, build.json and index.html are never served stale.
        assert "no-store" in c.get("/sw.js").headers["cache-control"]
        assert "no-store" in c.get("/build.json").headers["cache-control"]
        assert "no-cache" in c.get("/").headers["cache-control"]
        assert "immutable" in c.get("/assets/app-1234.js").headers["cache-control"]

        # Deploying a new UI build immediately changes build + ui_build.
        (static / "build.json").write_text('{"ui_build":"bbb222"}', encoding="utf-8")
        (static / "sw.js").write_text("const BUILD = 'bbb222';", encoding="utf-8")
        b2 = c.get("/api/config").json()
        assert b2["ui_build"] == "bbb222"
        assert b2["build"] != b1["build"]

        # Deploying a new SPK package version (_build.txt) also changes build + version.
        pkg = tmp_path / "pkg"
        pkg.mkdir()
        (pkg / "_build.txt").write_text("0.1.0-0099\n", encoding="utf-8")
        monkeypatch.setattr(photoatlas, "PACKAGE_DIR", pkg)
        monkeypatch.setattr(photoatlas, "_build_cache", None)
        b3 = c.get("/api/config").json()
        assert b3["version"] == "0.1.0-0099"
        assert b3["build"] != b2["build"]


def test_ocr_model_dir_ignores_empty_data_models_dir(cfg, tmp_path, monkeypatch):
    from photoatlas import config as config_mod

    # Fresh SPK postinst creates an empty <data_dir>/models directory.
    empty_var_models = cfg.data_dir / "models"
    empty_var_models.mkdir(parents=True, exist_ok=True)

    res_dir = tmp_path / "resources"
    bundled_models = res_dir / "models"
    bundled_models.mkdir(parents=True)
    (bundled_models / "det.onnx").write_bytes(b"fake-onnx")
    monkeypatch.setattr(config_mod, "RESOURCES_DIR", res_dir)

    cfg.ocr.model_dir = ""
    assert cfg.ocr_model_dir() == bundled_models

    # Once an actual .onnx file is placed in <data_dir>/models, it overrides bundled models.
    (empty_var_models / "custom.onnx").write_bytes(b"custom-onnx")
    assert cfg.ocr_model_dir() == empty_var_models


def test_symlink_containment_for_personal_spaces_and_eadir(cfg, tmp_path):
    from photoatlas.embed import embed_source
    from photoatlas.thumbs import ocr_source, synology_film, synology_thumb

    outside = tmp_path / "outside"
    outside.mkdir()
    secret_file = outside / "secret.jpg"
    secret_file.write_bytes(b"SECRET")
    outside_photos = outside / "Photos"
    outside_photos.mkdir()

    homes = tmp_path / "homes"
    alice_photos = homes / "alice" / "Photos"
    alice_photos.mkdir(parents=True)
    (homes / "evil").mkdir(parents=True)
    (homes / "bob").mkdir(parents=True)
    evil_link = homes / "evil" / "Photos"
    sibling_photos_link = homes / "bob" / "Photos"
    sibling_home_link = homes / "carol"
    shared = tmp_path / "shared"
    shared.mkdir()
    photo = shared / "IMG_1.jpg"
    photo.write_bytes(b"\xff\xd8valid\xff\xd9")
    ea = shared / "@eaDir" / "IMG_1.jpg"
    ea.mkdir(parents=True)
    thumb_link = ea / "SYNOPHOTO_THUMB_SM.jpg"
    xl_link = ea / "SYNOPHOTO_THUMB_XL.jpg"
    film_link = ea / "SYNOPHOTO_FILM_H.mp4"

    try:
        evil_link.symlink_to(outside_photos, target_is_directory=True)
        sibling_photos_link.symlink_to(alice_photos, target_is_directory=True)
        sibling_home_link.symlink_to(homes / "alice", target_is_directory=True)
        thumb_link.symlink_to(secret_file)
        xl_link.symlink_to(secret_file)
        film_link.symlink_to(secret_file)
    except OSError as exc:
        pytest.skip(f"symlinks not permitted in test environment: {exc}")

    cfg.library.homes_dir = str(homes)
    cfg.library.shared_dirs = [str(shared)]
    ids = {s.id for s in discover_spaces(cfg)}
    assert "home:alice" in ids
    assert "home:evil" not in ids
    assert "home:bob" not in ids    # cross-user sibling Photos symlink rejected
    assert "home:carol" not in ids  # symlinked home directory rejected

    assert synology_thumb(photo, "sm", root=shared) is None
    assert synology_thumb(photo, "sm") is None
    assert synology_film(photo, root=shared) is None
    assert synology_film(photo) is None
    assert ocr_source(photo, root=shared) == photo
    assert embed_source(photo, "image", root=shared) == photo
