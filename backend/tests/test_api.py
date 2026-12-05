from __future__ import annotations

import os
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from photoatlas import db
from photoatlas.api import create_app
from photoatlas.auth import AuthError, DsmAuthenticator, LoginRequest
from photoatlas.config import AuthConfig

H = {"X-Requested-With": "PhotoAtlas"}


@pytest.fixture
def app(cfg):
    app = create_app(cfg, start_background=False)
    sup = app.state.supervisor
    sup.scanner.scan(sup.spaces)
    return app


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


def login(client, user="alice", pw=None):
    r = client.post("/api/auth/login", json={"username": user, "password": pw or f"{user}-pw"}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def ids_by_name(client, **params):
    items = client.get("/api/photos", params={"limit": 500, **params}).json()["items"]
    out = {}
    for it in items:
        d = client.get(f"/api/photos/{it['id']}").json()
        out[d["filename"]] = it
    return out


def test_requires_login(client):
    assert client.get("/api/photos").status_code == 401
    assert client.get("/api/map/points").status_code == 401
    assert client.get("/api/config").status_code == 200


def test_login_csrf_and_rate_limit(client):
    r = client.post("/api/auth/login", json={"username": "alice", "password": "alice-pw"})
    assert r.status_code == 403
    for _ in range(3):
        r = client.post("/api/auth/login", json={"username": "alice", "password": "nope"}, headers=H)
        assert r.status_code == 401 and r.json()["error"] == "invalid"
    r = client.post("/api/auth/login", json={"username": "alice", "password": "alice-pw"}, headers=H)
    assert r.status_code == 429 and "Retry-After" in r.headers


def test_spaces_and_isolation(client, app):
    me = login(client)
    assert {s["id"] for s in me["spaces"]} == {"shared", "home:alice"}
    names = ids_by_name(client)
    assert set(names) == {
        "IMG_0001.jpg", "IMG_0002.jpg", "Screenshot 2022-03-04 at 10.11.12.png",
        "IMG_1002.JPG", "VID_20230802_101010.mp4", "private_alice.jpg",
    }
    assert names["IMG_1002.JPG"]["live"] is True  # MOV half is hidden, linked as Live Photo

    conn = db.connect(app.state.cfg.db_path)
    bob_id = conn.execute("SELECT id FROM photos WHERE filename = 'bob_secret.jpg'").fetchone()[0]
    for url in (f"/api/photos/{bob_id}", f"/api/photos/{bob_id}/thumb", f"/api/photos/{bob_id}/original"):
        assert client.get(url).status_code == 404
    r = client.post("/api/photos/summary", json={"ids": [bob_id]}, headers=H)
    assert r.json()["count"] == 0

    only_mine = client.get("/api/photos", params={"space": "personal"}).json()
    assert only_mine["total"] == 3
    client.post("/api/auth/logout", headers=H)
    assert client.get("/api/photos").status_code == 401
    login(client, "bob")
    assert {s["id"] for s in client.get("/api/auth/me").json()["spaces"]} == {"shared", "home:bob"}
    assert client.get(f"/api/photos/{bob_id}").status_code == 200


@pytest.mark.parametrize(
    "query,expected",
    [
        ("wroclaw", {"IMG_0002.jpg"}),          # city via geocoder (photo is in district Krzyki)
        ("WROCŁAW", {"IMG_0002.jpg"}),
        ("breslau", {"IMG_0002.jpg"}),          # alternate name
        ("krzyki", {"IMG_0002.jpg"}),
        ("chorwacja", {"IMG_0001.jpg"}),        # folder name
        ("croatia", {"IMG_0001.jpg"}),          # country
        ("polska", {"IMG_0002.jpg", "IMG_1002.JPG", "VID_20230802_101010.mp4"}),
        ("krak", {"IMG_1002.JPG", "VID_20230802_101010.mp4"}),  # prefix
        ("2023-07", {"IMG_0001.jpg"}),
        ("lipiec", {"IMG_0001.jpg"}),
        ("img_0001", {"IMG_0001.jpg"}),
        ("screenshot 2022", {"Screenshot 2022-03-04 at 10.11.12.png"}),
        ('" OR *', set()),
    ],
)
def test_search(client, query, expected):
    login(client)
    assert set(ids_by_name(client, q=query)) == expected


def test_ocr_text_search_and_filters(client, app):
    login(client)
    conn = db.connect(app.state.cfg.db_path)
    pid = conn.execute("SELECT id FROM photos WHERE filename = 'private_alice.jpg'").fetchone()[0]
    with db.tx(conn):
        boxes = '[["Apteka Pod Złotym Lwem",0.1,0.2,0.9,0.2,0.9,0.3,0.1,0.3],["Zażółć",0.1,0.35,0.5,0.35,0.5,0.45,0.1,0.45]]'
        conn.execute(
            "UPDATE photos SET ocr_text = ?, ocr_boxes = ?, ocr_status = 1 WHERE id = ?",
            ("Apteka Pod Złotym Lwem\nZażółć", boxes, pid),
        )
        db.update_fts(conn, pid)
    assert set(ids_by_name(client, q="zlotym")) == {"private_alice.jpg"}
    assert set(ids_by_name(client, q="zazolc apteka")) == {"private_alice.jpg"}
    detail = client.get(f"/api/photos/{pid}").json()
    assert detail["ocr_text"].startswith("Apteka")
    assert detail["ocr_boxes"] == [
        ["Apteka Pod Złotym Lwem", 0.1, 0.2, 0.9, 0.2, 0.9, 0.3, 0.1, 0.3],
        ["Zażółć", 0.1, 0.35, 0.5, 0.35, 0.5, 0.45, 0.1, 0.45],
    ]
    # Malformed stored ocr_boxes degrades to None instead of 500
    with db.tx(conn):
        conn.execute("UPDATE photos SET ocr_boxes = ? WHERE id = ?", ("{not-json", pid))
    assert client.get(f"/api/photos/{pid}").json()["ocr_boxes"] is None
    # OCR misread "Główny" as "Gtówny": still found, but only through the OCR column
    with db.tx(conn):
        conn.execute("UPDATE photos SET ocr_text = ? WHERE id = ?", ("Dworzec Gtówny", pid))
        db.update_fts(conn, pid)
    assert set(ids_by_name(client, q="glowny")) == {"private_alice.jpg"}
    assert set(ids_by_name(client, q="spatek")) == set()  # 't' in a query is never widened
    assert set(ids_by_name(client, **{"from": "2023-08", "to": "2023-08"})) == {"IMG_1002.JPG", "VID_20230802_101010.mp4"}
    assert set(ids_by_name(client, kind="video")) == {"VID_20230802_101010.mp4"}
    assert set(ids_by_name(client, bbox="16,43,17,44")) == {"IMG_0001.jpg"}
    assert client.get("/api/photos", params={"from": "garbage"}).status_code == 400


def test_detail_place_and_video_meta(client):
    login(client)
    names = ids_by_name(client)
    d = client.get(f"/api/photos/{names['IMG_0002.jpg']['id']}").json()
    assert d["place"]["label"] == "Krzyki, Wrocław, Poland"
    assert d["taken_at"] == "2023-05-01T09:00:00" and d["camera"] == "Apple iPhone 15 Pro"
    v = client.get(f"/api/photos/{names['VID_20230802_101010.mp4']['id']}").json()
    assert v["taken_at"] == "2023-08-02T10:10:10" and v["width"] == 1080 and v["duration"] == 12


def test_map_points_and_etag(client):
    login(client)
    r = client.get("/api/map/points")
    pts = r.json()["points"]
    assert len(pts) == 4  # GPS: IMG_0001, IMG_0002, IMG_1002, VID (live MOV hidden; bob excluded)
    assert sum(p[4] for p in pts) == 1
    r2 = client.get("/api/map/points", headers={"If-None-Match": r.headers["etag"]})
    assert r2.status_code == 304
    assert len(client.get("/api/map/points", params={"q": "chorwacja"}).json()["points"]) == 1
    s = client.post("/api/photos/summary", json={"ids": [p[0] for p in pts]}, headers=H).json()
    assert s["count"] == 4 and s["place"].startswith("Kraków, Poland")


def test_thumbs_original_video_range(client):
    login(client)
    names = ids_by_name(client)
    r = client.get(f"/api/photos/{names['IMG_0002.jpg']['id']}/thumb")
    assert r.content == b"\xff\xd8synology-thumb\xff\xd9"  # Synology @eaDir thumbnail reused
    r = client.get(f"/api/photos/{names['IMG_0001.jpg']['id']}/thumb", params={"size": "xl"})
    assert r.status_code == 200 and r.content[:2] == b"\xff\xd8"
    assert client.get(f"/api/photos/{names['IMG_0001.jpg']['id']}/thumb", params={"size": "huge"}).status_code == 400
    r = client.get(f"/api/photos/{names['IMG_0001.jpg']['id']}/original", params={"download": True})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    r = client.get(f"/api/photos/{names['IMG_1002.JPG']['id']}/video", headers={"Range": "bytes=0-15"})
    assert r.status_code == 206 and len(r.content) == 16 and r.content[4:8] == b"ftyp"
    assert client.get(f"/api/photos/{names['IMG_0001.jpg']['id']}/video").status_code == 404


def test_original_web_transcodes_heic(app, client, library):
    import io
    from PIL import Image

    alice_dir = library / "homes" / "alice" / "Photos"
    heic = alice_dir / "IMG_6457.HEIC"
    try:
        Image.new("RGB", (2000, 1500), (30, 120, 200)).save(heic, format="HEIF", quality=80)
    except Exception as exc:
        pytest.skip(f"cannot write HEIC: {exc}")
    raw = alice_dir / "IMG_9999.dng"
    raw.write_bytes(b"not-a-valid-raw")

    sup = app.state.supervisor
    sup.scanner.scan(sup.spaces)
    login(client)
    names = ids_by_name(client)
    heic_id = names["IMG_6457.HEIC"]["id"]
    jpg_id = names["IMG_0001.jpg"]["id"]
    dng_id = names["IMG_9999.dng"]["id"]

    # Raw original without ?web=true stays HEIC; download=true ignores web=true.
    r_raw = client.get(f"/api/photos/{heic_id}/original")
    assert r_raw.status_code == 200 and r_raw.headers["content-type"] == "image/heic"
    r_dl = client.get(f"/api/photos/{heic_id}/original", params={"download": True, "web": True})
    assert r_dl.status_code == 200 and r_dl.headers["content-type"] == "image/heic" and "attachment" in r_dl.headers["content-disposition"]

    # ?web=true renders HEIC as full-resolution JPEG.
    r_web = client.get(f"/api/photos/{heic_id}/original", params={"web": True})
    assert r_web.status_code == 200 and r_web.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(r_web.content)) as im:
        assert im.size == (2000, 1500)

    # Web-native JPEGs are served directly without touching cache/full.
    r_jpg = client.get(f"/api/photos/{jpg_id}/original", params={"web": True})
    assert r_jpg.status_code == 200 and r_jpg.headers["content-type"] == "image/jpeg"
    assert not list((app.state.cfg.cache_dir / "full").glob(f"{jpg_id}_*.jpg"))

    # Unsupported RAW formats return 415 so the viewer falls back cleanly.
    assert client.get(f"/api/photos/{dng_id}/original", params={"web": True}).status_code == 415


def test_security_headers_and_admin(client):
    r = client.get("/api/config")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert "https://tile.openstreetmap.org" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    login(client, "bob")
    assert client.post("/api/admin/rescan", headers=H).status_code == 403
    client.post("/api/auth/logout", headers=H)
    login(client, "alice")
    assert client.post("/api/admin/rescan", headers=H).status_code == 202
    st = client.get("/api/status").json()
    assert st["total"] == 6 and st["with_location"] == 4 and st["geocoder"] is True


def test_incremental_rescan(app, library):
    sup = app.state.supervisor
    res = sup.scanner.scan(sup.spaces)
    assert res["shared"]["unchanged"] == 3 and res["shared"]["added"] == 0
    p = library / "photo" / "2023" / "Spacer" / "IMG_0002.jpg"
    os.utime(p, (time.time(), time.time() + 100))
    (library / "photo" / "misc" / "Screenshot 2022-03-04 at 10.11.12.png").unlink()
    # the live MOV disappears -> the image is no longer a Live Photo
    (library / "homes" / "alice" / "Photos" / "MobileBackup" / "IMG_1002.MOV").unlink()
    res = sup.scanner.scan(sup.spaces)
    assert res["shared"]["updated"] == 1 and res["shared"]["removed"] == 1
    assert res["home:alice"]["removed"] == 1
    conn = db.connect(app.state.cfg.db_path)
    assert conn.execute("SELECT live_video_id FROM photos WHERE filename = 'IMG_1002.JPG'").fetchone()[0] is None


def test_unmounted_space_is_not_wiped(app, library, tmp_path):
    sup = app.state.supervisor
    shared = library / "photo"
    shared.rename(tmp_path / "moved")
    res = sup.scanner.scan(sup.spaces)
    assert "shared" not in res
    conn = db.connect(app.state.cfg.db_path)
    assert conn.execute("SELECT COUNT(*) FROM photos WHERE space = 'shared'").fetchone()[0] == 3


# --- DSM authenticator against a mocked DSM web API ------------------------


def dsm_transport(calls: list):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/webapi/query.cgi":
            return httpx.Response(200, json={"success": True, "data": {"SYNO.API.Auth": {"path": "entry.cgi", "maxVersion": 7}}})
        if request.method == "POST":
            form = dict(httpx.QueryParams(request.content.decode()))
            if form.get("method") == "logout":
                return httpx.Response(200, json={"success": True})
            if form["passwd"] != "secret":
                return httpx.Response(200, json={"success": False, "error": {"code": 400}})
            if form.get("account") == "twofa":
                if "otp_code" not in form:
                    return httpx.Response(200, json={"success": False, "error": {"code": 403}})
                if form["otp_code"] != "123456":
                    return httpx.Response(200, json={"success": False, "error": {"code": 404}})
            return httpx.Response(200, json={"success": True, "data": {"sid": "SID123"}})
        return httpx.Response(200, json={"success": True})

    return httpx.MockTransport(handler)


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_dsm_authenticator(anyio_backend):
    calls: list[httpx.Request] = []
    auth = DsmAuthenticator(AuthConfig(dsm_url="http://dsm.local:5000"), transport=dsm_transport(calls))
    assert await auth.verify(LoginRequest("piotr", "secret")) == "piotr"
    post_calls = [c for c in calls if c.method == "POST"]
    login_call = post_calls[0]
    logout_call = post_calls[1]
    assert b"passwd=secret" in login_call.content and "passwd" not in str(login_call.url)  # never in URL
    assert b"method=logout" in logout_call.content and b"_sid=SID123" in logout_call.content
    assert "SID123" not in str(logout_call.url)  # _sid never in URL/logs
    with pytest.raises(AuthError) as e:
        await auth.verify(LoginRequest("piotr", "wrong"))
    assert e.value.code == "invalid" and e.value.counts
    with pytest.raises(AuthError) as e:
        await auth.verify(LoginRequest("twofa", "secret"))
    assert e.value.code == "otp_required" and not e.value.counts
    with pytest.raises(AuthError) as e:
        await auth.verify(LoginRequest("twofa", "secret", "000000"))
    assert e.value.code == "otp_invalid"
    assert await auth.verify(LoginRequest("twofa", "secret", "123456")) == "twofa"


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_dsm_authenticator_rejects_missing_sid_and_disables_env_proxy(anyio_backend):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/webapi/query.cgi":
            return httpx.Response(200, json={"success": True, "data": {"SYNO.API.Auth": {"path": "entry.cgi"}}})
        if request.method == "POST":
            form = dict(httpx.QueryParams(request.content.decode()))
            if form["account"] == "empty":
                return httpx.Response(200, json={"success": True, "data": {"sid": "   "}})
            return httpx.Response(200, json={"success": True, "data": {}})
        return httpx.Response(200, json={"success": True})

    auth = DsmAuthenticator(AuthConfig(dsm_url="http://127.0.0.1:5000"), transport=httpx.MockTransport(handler))
    c = auth._client("http://127.0.0.1:5000", True)
    try:
        assert c._trust_env is False
    finally:
        await c.aclose()

    for user in ("nosid", "empty"):
        with pytest.raises(AuthError) as exc:
            await auth.verify(LoginRequest(user, "secret"))
        assert exc.value.status == 503


def test_rate_limiter_bounds_key_store_and_prunes():
    from photoatlas.auth import RateLimiter

    rl = RateLimiter(max_failures=2, window_seconds=60, max_keys=5)
    assert rl.blocked("never-seen") == 0.0
    assert len(rl._hits) == 0  # blocked() must not insert empty keys

    for i in range(20):
        rl.fail(f"ip:{i}")
    assert len(rl._hits) == 5
    # Newest keys retained, oldest evicted
    assert "ip:19" in rl._hits and "ip:0" not in rl._hits

    rl.fail("ip:19")
    assert rl.blocked("ip:19") > 0

    # Expired keys are pruned before evicting active keys
    rl_short = RateLimiter(max_failures=1, window_seconds=0.05, max_keys=2)
    rl_short.fail("old1")
    rl_short.fail("old2")
    time.sleep(0.08)
    rl_short.fail("fresh")
    assert list(rl_short._hits.keys()) == ["fresh"]


def test_session_store_enforces_absolute_max_lifetime(tmp_path):
    from photoatlas.auth import SessionStore

    db_path = tmp_path / "sess.db"
    db.init_db(db_path)
    pool = db.ConnectionPool(db_path)
    store = SessionStore(pool, days=10, max_days=20)
    token = store.create("alice", "127.0.0.1", "pytest")

    # Simulate a session created 15 days ago and last seen 2 hours ago -> renewal capped at created + 20d.
    conn = pool.get()
    now = time.time()
    created = now - 15 * 86400
    with db.tx(conn):
        conn.execute(
            "UPDATE sessions SET created = ?, last_seen = ?, expires = ?",
            (created, now - 7200, now + 5 * 86400),
        )
    assert store.get(token) == "alice"
    row = conn.execute("SELECT expires FROM sessions").fetchone()
    assert abs(row["expires"] - (created + 20 * 86400)) < 2

    # Once past created + max_ttl, session is rejected even if expires was somehow in the future.
    with db.tx(conn):
        conn.execute(
            "UPDATE sessions SET created = ?, expires = ?",
            (now - 21 * 86400, now + 86400),
        )
    assert store.get(token) is None
