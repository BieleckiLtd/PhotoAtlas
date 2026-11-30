"""PC backfill: export waiting photos, import OCR text and visual search vectors."""

from __future__ import annotations

import io

import numpy as np
from fastapi.testclient import TestClient

from photoatlas import db
from photoatlas.api import create_app
from photoatlas.backfill import export_pending, export_vectors, import_results, read_export, write_results
from photoatlas.embed import configured_name

H = {"X-Requested-With": "PhotoAtlas"}


def _app(cfg):
    cfg.ocr.enabled = True
    cfg.semantic.enabled = True
    app = create_app(cfg, start_background=False)
    sup = app.state.supervisor
    sup.scanner.scan(sup.spaces)
    return app


def _export(cfg, tmp_path, **kw):
    buf = io.BytesIO()
    n = export_pending(cfg, buf, **kw)
    tmp_path.mkdir(parents=True, exist_ok=True)
    tar = tmp_path / "export.tar"
    tar.write_bytes(buf.getvalue())
    return n, read_export(tar, tmp_path / "files")


def test_export_import_round_trip(cfg, tmp_path):
    app = _app(cfg)
    conn = db.connect(cfg.db_path)
    images = conn.execute("SELECT COUNT(*) FROM photos WHERE kind = 'image' AND hidden = 0").fetchone()[0]

    n, manifest = _export(cfg, tmp_path, limit=100)
    assert n == len(manifest["items"]) > 0
    assert manifest["embed"]["model"] == configured_name(cfg)
    assert manifest["pending"]["ocr"] == images
    ocr_items = [it for it in manifest["items"] if it["ocr"]]
    embed_items = [it for it in manifest["items"] if it["embed"]]
    assert len(ocr_items) == images
    for it in manifest["items"]:
        for arc in (it["ocr"], it["embed"]):
            assert arc is None or (tmp_path / "files" / arc).is_file()

    # The PC finds text in one photo and nothing in the others.
    target = ocr_items[0]
    ocr = [
        {"id": it["id"], "size": it["size"], "mtime": it["mtime"],
         "text": "Apteka Pod Złotym Lwem" if it is target else None, "boxes": None}
        for it in ocr_items
    ]
    rng = np.random.default_rng(1)
    vectors = [(it, rng.standard_normal(768).astype(np.float32)) for it in embed_items]
    buf = io.BytesIO()
    write_results(buf, ocr, manifest["embed"]["model"], vectors)
    counts = import_results(cfg, io.BytesIO(buf.getvalue()))
    assert counts == {"ocr": len(ocr_items), "ocr_skipped": 0, "embed": len(embed_items), "embed_skipped": 0}

    assert conn.execute("SELECT COUNT(*) FROM photos WHERE ocr_status = 0 AND kind = 'image'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0] == len(embed_items)
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"username": "alice", "password": "alice-pw"}, headers=H)
        items = c.get("/api/photos", params={"q": "zlotym"}).json()["items"]
        assert [it["id"] for it in items] == [target["id"]]

    # All stored vectors can be pulled to a PC for measuring search cutoffs.
    out = io.BytesIO()
    assert export_vectors(cfg, out) == len(embed_items)
    dump = np.load(io.BytesIO(out.getvalue()))
    assert str(dump["model"]) == configured_name(cfg)
    assert sorted(dump["ids"].tolist()) == sorted(it["id"] for it in embed_items)
    assert dump["vecs"].shape == (len(embed_items), 768) and len(dump["paths"]) == len(embed_items)

    # Importing the same results again changes nothing.
    again = import_results(cfg, io.BytesIO(buf.getvalue()))
    assert again["ocr"] == 0 and again["embed"] == 0
    assert again["ocr_skipped"] == len(ocr_items) and again["embed_skipped"] == len(embed_items)

    # Nothing is left to export (videos without a thumbnail stay for the NAS to mark).
    n, manifest = _export(cfg, tmp_path / "second", limit=100)
    assert n == 0 and manifest["pending"]["ocr"] == 0


def test_import_skips_photos_that_changed(cfg, tmp_path):
    _app(cfg)
    _, manifest = _export(cfg, tmp_path, limit=100, embed=False)
    assert manifest["embed"] is None and all(it["embed"] is None for it in manifest["items"])
    it = manifest["items"][0]
    stale = [{"id": it["id"], "size": it["size"] + 1, "mtime": it["mtime"], "text": "old", "boxes": None}]
    buf = io.BytesIO()
    write_results(buf, stale, None, [])
    assert import_results(cfg, io.BytesIO(buf.getvalue()))["ocr_skipped"] == 1


def test_text_recognition_switch(cfg, tmp_path):
    from photoatlas.ocr import is_enabled as ocr_enabled

    app = _app(cfg)
    sup = app.state.supervisor
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"username": "alice", "password": "alice-pw"}, headers=H)
        assert c.get("/api/status").json()["ocr_enabled"] is True
        assert c.post("/api/admin/ocr/disable", headers=H).json() == {"enabled": False}
        assert c.get("/api/status").json()["ocr_enabled"] is False
        conn = db.connect(cfg.db_path)
        assert not ocr_enabled(cfg, conn)
        conn.close()

        # Off: no text recognition worker, no text work for the PC; visual search still exported.
        sup._manage_ocr()
        assert not sup.ocr_running()
        _, manifest = _export(cfg, tmp_path, limit=100)
        assert manifest["ocr"] is None and manifest["embed"] is not None
        assert all(it["ocr"] is None for it in manifest["items"])

        assert c.post("/api/admin/ocr/enable", headers=H).json() == {"enabled": True}
        assert c.get("/api/status").json()["ocr_enabled"] is True
        _, manifest = _export(cfg, tmp_path / "on", limit=100)
        assert manifest["ocr"] is not None

        c.post("/api/auth/logout", headers=H)
        c.post("/api/auth/login", json={"username": "bob", "password": "bob-pw"}, headers=H)
        assert c.post("/api/admin/ocr/disable", headers=H).status_code == 403
