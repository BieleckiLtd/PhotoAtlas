"""Opt-in semantic search: model installer, admin toggle, and hybrid search integration."""

from __future__ import annotations

import time

import httpx
import numpy as np
from fastapi.testclient import TestClient

from photoatlas import db
from photoatlas.api import create_app
from photoatlas.embed import (
    ModelInstaller, configured_name, models_installed, neutral_language, required_files, store_vector, bump_embed_gen,
)

H = {"X-Requested-With": "PhotoAtlas"}


def _fake_client_factory(payloads: dict[str, bytes]):
    def handler(req: httpx.Request) -> httpx.Response:
        rel = req.url.path.lstrip("/")
        data = payloads.get(rel)
        if data is None:
            return httpx.Response(404)
        if req.method == "HEAD":
            return httpx.Response(200, headers={"Content-Length": str(len(data))})
        return httpx.Response(200, content=data, headers={"Content-Length": str(len(data))})

    return lambda: httpx.Client(transport=httpx.MockTransport(handler))


def _sign_in(app, user="alice") -> TestClient:
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"username": user, "password": f"{user}-pw"}, headers=H)
    assert r.status_code == 200, r.text
    return c


def test_semantic_opt_in_download_disable_and_uninstall(cfg):
    cfg.semantic.enabled = False
    cfg.semantic.text_dtype = "q8"
    cfg.semantic.vision_dtype = "q8"
    cfg.semantic.model_dir = str(cfg.data_dir / "models" / "embeddinggemma-2")
    files = required_files("q8", "q8")
    payloads = {f: f"fake-{f}".encode() * 64 for f in files}
    installer = ModelInstaller(cfg, base_url="https://models.test/", client_factory=_fake_client_factory(payloads))
    app = create_app(cfg, start_background=False, semantic_installer=installer)

    alice = _sign_in(app, "alice")
    bob = _sign_in(app, "bob")

    # Off by default; non-admins cannot toggle.
    st = alice.get("/api/status").json()["semantic"]
    assert st["enabled"] is False and st["installed"] is False
    assert bob.post("/api/admin/semantic/enable", headers=H).status_code == 403

    # Admin opts in -> downloads model files into <data_dir>/models/embeddinggemma-2.
    r = alice.post("/api/admin/semantic/enable", headers=H)
    assert r.status_code == 200 and r.json()["enabled"] is True

    # Wait for the tiny mock download thread to finish.
    for _ in range(50):
        st = alice.get("/api/status").json()["semantic"]
        if st["download"]["state"] == "idle" and st["installed"]:
            break
        time.sleep(0.05)
    assert st["installed"] is True and st["can_uninstall"] is True
    assert models_installed(cfg) is True

    # Disable keeps model files on disk, turns semantic off.
    st = alice.post("/api/admin/semantic/disable", headers=H).json()
    assert st["enabled"] is False and st["installed"] is True

    # Uninstall deletes model files and resets state.
    st = alice.post("/api/admin/semantic/uninstall", headers=H).json()
    assert st["enabled"] is False and st["installed"] is False and st["can_uninstall"] is False
    assert models_installed(cfg) is False


def test_hybrid_semantic_and_keyword_search(cfg):
    cfg.semantic.enabled = True

    class FakeEmbedder:
        def embed_queries(self, queries):
            v = np.zeros((len(queries), 768), np.float32)
            v[:, 0] = 1.0  # matches photo with dim 0 = 1.0
            return v

    app = create_app(cfg, start_background=False, semantic_embedder=FakeEmbedder)
    sup = app.state.supervisor
    sup.scanner.scan(sup.spaces)

    alice = _sign_in(app, "alice")
    all_items = alice.get("/api/photos", params={"limit": 500}).json()["items"]
    assert len(all_items) >= 3

    # Give the first photo a matching vector and the rest orthogonal vectors.
    conn = db.connect(cfg.db_path)
    model = configured_name(cfg)
    target_id = all_items[0]["id"]
    with db.tx(conn):
        for i, it in enumerate(all_items):
            row = conn.execute("SELECT size, mtime FROM photos WHERE id = ?", (it["id"],)).fetchone()
            vec = np.zeros(768, np.float32)
            vec[0 if i == 0 else min(i, 767)] = 1.0
            store_vector(conn, it["id"], row["size"], row["mtime"], model, vec)
        bump_embed_gen(conn)
    conn.close()

    assert alice.get("/api/config").json()["semantic_ready"] is True
    assert alice.post("/api/search/warm", headers=H).json()["ready"] is True

    # Keyword matches can be shown before the (slow) visual search has run.
    quick = alice.get("/api/photos", params={"q": "spacer", "sort": "relevance", "visual": 0}).json()
    assert quick["mode"] == "fts" and quick["visual_pending"] is True and len(quick["items"]) == 1
    keyword_id = quick["items"][0]["id"]
    assert keyword_id != target_id
    full = alice.get("/api/photos", params={"q": "spacer", "sort": "relevance"}).json()
    assert full["mode"] == "hybrid" and full["visual_pending"] is False and full["total"] == 2
    assert [it["id"] for it in full["items"]] == [target_id, keyword_id]  # equal rank: newest first
    # Once a query was searched, the quick request has its visual matches too.
    again = alice.get("/api/photos", params={"q": "spacer", "sort": "relevance", "visual": 0}).json()
    assert again["visual_pending"] is False and again["items"] == full["items"]

    # Query with no keyword match still finds the visually matching photo via hybrid search.
    res = alice.get("/api/photos", params={"q": "golden retriever", "sort": "relevance"}).json()
    assert res["mode"] == "hybrid"
    assert [it["id"] for it in res["items"]] == [target_id]

    # Disabling semantic search immediately stops visual matching.
    alice.post("/api/admin/semantic/disable", headers=H)
    res2 = alice.get("/api/photos", params={"q": "golden retriever", "sort": "relevance"}).json()
    assert res2["items"] == []


def test_semantic_uninstall_refuses_custom_model_dir(cfg, tmp_path):
    custom_dir = tmp_path / "custom_models"
    (custom_dir / "onnx").mkdir(parents=True)
    for rel in required_files("q8", "q8"):
        (custom_dir / rel).write_bytes(b"precious-data")

    cfg.semantic.enabled = True
    cfg.semantic.text_dtype = "q8"
    cfg.semantic.vision_dtype = "q8"
    cfg.semantic.model_dir = str(custom_dir)

    installer = ModelInstaller(cfg)
    assert installer.can_uninstall() is False
    app = create_app(cfg, start_background=False, semantic_installer=installer)
    alice = _sign_in(app, "alice")

    r = alice.post("/api/admin/semantic/uninstall", headers=H)
    assert r.status_code == 400
    # Custom directory and its files must remain untouched.
    assert custom_dir.is_dir()
    assert (custom_dir / "config.json").read_bytes() == b"precious-data"


def test_semantic_installer_verifies_sha256_checksums(cfg):
    import hashlib

    cfg.semantic.enabled = False
    cfg.semantic.text_dtype = "q8"
    cfg.semantic.vision_dtype = "q8"
    cfg.semantic.model_dir = ""

    files = required_files("q8", "q8")
    good_payloads = {f: f"verified-{f}".encode() * 32 for f in files}
    expected = {f: hashlib.sha256(data).hexdigest() for f, data in good_payloads.items()}

    # Tamper with one downloaded file -> installer must fail and not commit the corrupted file.
    bad_payloads = dict(good_payloads)
    bad_payloads["config.json"] = b"tampered-payload"
    bad_installer = ModelInstaller(
        cfg,
        base_url="https://models.test/",
        client_factory=_fake_client_factory(bad_payloads),
        expected_hashes=expected,
    )
    assert bad_installer.start() is True
    for _ in range(50):
        st = bad_installer.status()
        if st["state"] != "downloading":
            break
        time.sleep(0.05)
    assert st["state"] == "error" and "SHA-256" in (st["error"] or "")
    assert not (bad_installer.managed_dir / "config.json").exists()
    assert not (bad_installer.managed_dir / "config.json.part").exists()

    # Pre-existing corrupted file is re-downloaded and passes once valid payloads are served.
    bad_installer.managed_dir.mkdir(parents=True, exist_ok=True)
    (bad_installer.managed_dir / "config.json").write_bytes(b"corrupted-on-disk")
    good_installer = ModelInstaller(
        cfg,
        base_url="https://models.test/",
        client_factory=_fake_client_factory(good_payloads),
        expected_hashes=expected,
    )
    assert good_installer.start() is True
    for _ in range(50):
        st = good_installer.status()
        if st["state"] == "idle" and models_installed(cfg):
            break
        time.sleep(0.05)
    assert st["state"] == "idle" and st["error"] is None
    assert (good_installer.managed_dir / "config.json").read_bytes() == good_payloads["config.json"]


def test_semantic_search_is_space_scoped_and_works_on_small_libraries(cfg):
    cfg.semantic.enabled = True

    class FakeEmbedder:
        def embed_queries(self, queries):
            v = np.zeros((len(queries), 768), np.float32)
            v[:, 0] = 1.0
            return v

    app = create_app(cfg, start_background=False, semantic_embedder=FakeEmbedder)
    sup = app.state.supervisor
    sup.scanner.scan(sup.spaces)

    conn = db.connect(cfg.db_path)
    model = configured_name(cfg)
    alice_rows = conn.execute(
        "SELECT id, size, mtime FROM photos WHERE space = 'home:alice' AND hidden = 0 ORDER BY id"
    ).fetchall()
    bob_rows = conn.execute(
        "SELECT id, size, mtime FROM photos WHERE space = 'home:bob' AND hidden = 0 ORDER BY id"
    ).fetchall()
    assert len(alice_rows) >= 2 and len(bob_rows) >= 1

    with db.tx(conn):
        # Embed 3 Alice photos (only the first matches dim 0) and Bob's private photo (also matches dim 0).
        for i, row in enumerate(alice_rows[:3]):
            vec = np.zeros(768, np.float32)
            vec[0 if i == 0 else i + 1] = 1.0
            store_vector(conn, row["id"], row["size"], row["mtime"], model, vec)
        for row in bob_rows:
            vec = np.zeros(768, np.float32)
            vec[0] = 1.0
            store_vector(conn, row["id"], row["size"], row["mtime"], model, vec)
        bump_embed_gen(conn)
    conn.close()

    alice = _sign_in(app, "alice")
    bob = _sign_in(app, "bob")

    # Vector counts in /api/status are scoped to each user's visible spaces (Bob's vector does not leak to Alice).
    assert alice.get("/api/status").json()["semantic"]["vectors"] == len(alice_rows[:3])
    assert bob.get("/api/status").json()["semantic"]["vectors"] == len(bob_rows)

    # With the default threshold and only 3 photos, Alice finds her matching photo.
    res = alice.get("/api/photos", params={"q": "golden retriever", "sort": "relevance"}).json()
    assert res["mode"] == "hybrid"
    assert [it["id"] for it in res["items"]] == [alice_rows[0]["id"]]


def test_semantic_installer_enforces_size_cap_and_promotes_complete_part(cfg):
    import hashlib

    cfg.semantic.enabled = False
    cfg.semantic.text_dtype = "q8"
    cfg.semantic.vision_dtype = "q8"
    cfg.semantic.model_dir = ""

    files = required_files("q8", "q8")
    payloads = {f: f"sized-{f}".encode() * 16 for f in files}
    hashes = {f: hashlib.sha256(d).hexdigest() for f, d in payloads.items()}
    sizes = {f: len(d) for f, d in payloads.items()}

    # Oversized payload rejected before committing
    oversized = dict(payloads)
    oversized["config.json"] = payloads["config.json"] + b"EXTRA"
    inst_over = ModelInstaller(
        cfg,
        base_url="https://models.test/",
        client_factory=_fake_client_factory(oversized),
        expected_hashes=hashes,
        expected_sizes=sizes,
    )
    inst_over.start()
    for _ in range(50):
        st = inst_over.status()
        if st["state"] != "downloading":
            break
        time.sleep(0.05)
    assert st["state"] == "error" and "exceed" in (st["error"] or "").lower()
    assert not (inst_over.managed_dir / "config.json").exists()

    # Pre-existing already-complete .part file is promoted directly without hitting HTTP 416.
    inst_over.managed_dir.mkdir(parents=True, exist_ok=True)
    (inst_over.managed_dir / "config.json.part").write_bytes(payloads["config.json"])
    inst_ok = ModelInstaller(
        cfg,
        base_url="https://models.test/",
        client_factory=_fake_client_factory(payloads),
        expected_hashes=hashes,
        expected_sizes=sizes,
    )
    inst_ok.start()
    for _ in range(50):
        st = inst_ok.status()
        if st["state"] == "idle" and models_installed(cfg):
            break
        time.sleep(0.05)
    assert st["state"] == "idle" and st["error"] is None
    assert (inst_ok.managed_dir / "config.json").read_bytes() == payloads["config.json"]


def test_semantic_search_ignores_photos_that_are_only_slightly_closer(cfg):
    """A query with nothing to find returns nothing, not its least unlikely photos."""
    cfg.semantic.enabled = True

    class FakeEmbedder:
        def embed_queries(self, queries):
            v = np.zeros((len(queries), 768), np.float32)
            v[:, 0] = 1.0
            return v

    app = create_app(cfg, start_background=False, semantic_embedder=FakeEmbedder)
    sup = app.state.supervisor
    sup.scanner.scan(sup.spaces)
    alice = _sign_in(app, "alice")
    items = alice.get("/api/photos", params={"limit": 500}).json()["items"]
    assert len(items) >= 3
    conn = db.connect(cfg.db_path)
    model = configured_name(cfg)

    def give_scores(best: float, rest: float = 0.60):
        with db.tx(conn):
            for i, it in enumerate(items):
                row = conn.execute("SELECT size, mtime FROM photos WHERE id = ?", (it["id"],)).fetchone()
                conn.execute("UPDATE photos SET embed_status = 0 WHERE id = ?", (it["id"],))
                sim = best if i == 0 else rest
                vec = np.zeros(768, np.float32)
                vec[0], vec[1 + i] = sim, np.sqrt(1 - sim * sim)
                store_vector(conn, it["id"], row["size"], row["mtime"], model, vec)
            bump_embed_gen(conn)

    def search():
        return [it["id"] for it in alice.get("/api/photos", params={"q": "golden retriever"}).json()["items"]]

    give_scores(best=0.65)  # one photo is the closest, but not by much
    assert search() == []
    give_scores(best=0.78)  # a real match stands well above the rest
    assert search() == [items[0]["id"]]
    conn.close()


def test_queries_are_moved_to_the_english_level_of_the_language_direction():
    import base64

    from photoatlas import lang_axis

    axis = np.frombuffer(base64.b64decode("".join(lang_axis.AXIS_F16_B64)), "<f2").astype(np.float32)
    axis /= np.linalg.norm(axis)
    rng = np.random.default_rng(3)
    other = rng.standard_normal(768).astype(np.float32)
    other -= (other @ axis) * axis
    other /= np.linalg.norm(other)
    level = lang_axis.ENGLISH_LEVEL

    def query(at):  # a unit vector sitting at `at` on the language direction
        return at * axis + np.sqrt(1 - at * at) * other

    english, polish = query(level), query(0.16)
    assert np.allclose(neutral_language(english), english, atol=1e-5)  # English phrases stay put
    moved = neutral_language(polish)
    assert abs(float(moved @ axis) - level) < 0.01 and abs(float(np.linalg.norm(moved)) - 1) < 1e-5
    assert float(moved @ other) > 0.99  # what the phrase is about is kept
    both = neutral_language(np.stack([english, polish]))
    assert np.allclose(both[1], moved, atol=1e-6)
