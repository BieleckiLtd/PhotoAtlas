# PhotoAtlas

Self-hosted photo browser for a Synology NAS: your Synology Photos library **on a map**
(clustered thumbnails like the iPhone "Places" view) and **keyword search** across text
visible in photos (OCR), place names, folders, file names and dates — diacritic-insensitive
("wroclaw" finds "Wrocław") — plus **optional on-NAS AI visual search** (opt-in inside the app).
Native DSM 7.2+ package; photo folders are accessed **read-only**.

See [docs/DEPLOY.md](docs/DEPLOY.md) for installing on your Synology NAS.

## How it works

```
backend/photoatlas/   Python 3.12 + FastAPI
  scanner.py          incremental read-only scan (size+mtime), Live Photo pairing, deletions
  metadata.py         EXIF date/GPS (JPEG, HEIC via pillow-heif, PNG, TIFF…), filename/mtime fallback
  mp4meta.py          MOV/MP4 creation time, duration, size, GPS (©xyz / Apple ISO6709 keys)
  geocode.py          offline reverse geocoding (GeoNames, 0.5° grid; district → city)
  ocr.py              RapidOCR (PP-OCR ONNX, Latin model) in a low-priority subprocess
  embed.py            optional EmbeddingGemma 2 visual search (opt-in in-app download + indexing)
  thumbs.py           reuses Synology @eaDir thumbnails / video previews, cache fallback
  db.py, search.py    SQLite + FTS5 + hybrid reciprocal rank fusion
  auth.py             DSM login (+2FA) via SYNO.API.Auth (auto-detects local DSM port/HTTPS)
  api.py              JSON API, file serving with range requests, security headers
frontend/             Svelte 5 + Leaflet + Supercluster, PWA (built into backend/photoatlas/static)
spk/                  DSM 7 package skeleton (INFO, scripts, privilege/resource, port-config, wizard, UI entry)
tools/                build_spk.py, fetch_geonames.py, fetch_ocr_models.py, make_icons.py,
                      make_sample_library.py
```

Each DSM user signs in with their existing Synology account (including 2FA) and sees the
shared space(s) plus their own `homes/<user>/Photos`. Live Photo `.MOV` halves are hidden
and played from the photo's **LIVE** button.

### Optional AI Visual Search

To keep the Synology package lightweight (~190 MB), the EmbeddingGemma 2 visual search model
is not bundled in the `.spk`. DSM administrators can opt in at any time from **Library → ⋯ →
Visual search (optional AI)** to download the open-source q8 ONNX model (~520 MB) directly
onto the NAS and remove it again whenever they wish. Everything runs locally on the NAS.

## Development (Windows / macOS / Linux)

Requires **Python 3.12+** and **Node.js 20+**. On macOS/Linux replace `.venv\Scripts\python`
with `.venv/bin/python`.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e "backend[dev]"
.venv\Scripts\python tools\fetch_geonames.py        # resources/geonames.sqlite (~19 MB)
.venv\Scripts\python tools\fetch_ocr_models.py      # resources/models/*.onnx (~17 MB)
.venv\Scripts\python tools\make_sample_library.py   # dev/library with ~190 fake photos
cd frontend; npm install; npm run build; cd ..
.venv\Scripts\python -m photoatlas --config dev/photoatlas.dev.toml serve
```

Open http://localhost:8771 and sign in as `demo` / `demo` (or `anna` / `anna`): dev mode
uses the users from `dev/photoatlas.dev.toml` instead of DSM. For UI work with hot reload
run `npm run dev` in `frontend/` (proxies `/api` to port 8771) and open http://localhost:5173.

Tests: `.venv\Scripts\pytest backend\tests` (the real-OCR test runs when the models are
present; select/skip it with `-m ocr` / `-m "not ocr"`).

CLI: `python -m photoatlas --config <toml> {serve|scan|status|ocr-test IMG|rebuild-fts}`.

## Building the Synology NAS package (.spk)

```powershell
.venv\Scripts\python tools\build_spk.py --arch x86_64
.venv\Scripts\python tools\build_spk.py --arch aarch64
```

Bundles a portable CPython (`python-build-standalone`), Linux wheels for the NAS platform,
the app, the web UI, OCR models and the GeoNames database into
`dist/PhotoAtlas-<arch>-<version>.spk`. Requires DSM 7.2+ (glibc ≥ 2.28 for onnxruntime).

## Data & Licences

PhotoAtlas is released under the [MIT License](LICENSE).

- Place names: [GeoNames](https://www.geonames.org) (CC BY 4.0)
- Map tiles: © OpenStreetMap contributors
- OCR models: PaddleOCR (Apache-2.0) via RapidOCR
- Optional visual search model: EmbeddingGemma 2 ONNX (Apache-2.0)
