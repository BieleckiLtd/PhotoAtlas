# Agent Instructions — PhotoAtlas

## Build & Tests

- **Backend tests:** `.\.venv\Scripts\pytest backend\tests -m "not ocr"` (or omit `-m` to include the real OCR test)
- **Frontend production build:** `Set-Location frontend; npm run build` (writes to `backend/photoatlas/static/`, stamps `sw.js` with `pa-shell-<ui_build>` + emitted `/assets/*` list, and writes `build.json`).
- **Build Synology DSM 7 package (.spk):**
  ```powershell
  .\.venv\Scripts\python tools\build_spk.py --arch x86_64
  .\.venv\Scripts\python tools\build_spk.py --arch aarch64
  ```
- Optional private/personal extensions (if present in the gitignored `personal/` directory) have their own instructions in `personal/AGENTS.md`.

## Deployment channels

PhotoAtlas ships through two channels built from the same code base:

1. **Public:** the open-source package built by `tools/build_spk.py` and published on GitHub Releases with `catalog.json` (`tools/make_catalog.py`). The Package Center source at `https://photoatlas.bieleckiltd.workers.dev` (Cloudflare Worker in `tools/package-source/`) serves the newest release. Release steps are in `docs/DEPLOY.md` §7. It must never contain anything from `personal/`.
2. **Private overlay** (only when `personal/` is present): the public code plus the extras described in `personal/AGENTS.md`.

Common functions, fixes and changes must always reach **both** channels:

- Put shared code in the public code base (`backend/photoatlas`, `frontend/src`, `spk/`, `tools/`), not in `personal/`. Keep only the private extras in `personal/`.
- After a shared change, ship it on both channels: publish a public release, and build and deploy the private overlay as its instructions say.
- If a shared change breaks the overlay (renamed hooks, moved UI, changed APIs), update `personal/` in the same piece of work.
- Before pushing or releasing public code, check it for private details such as user names, LAN addresses, domains, keys or overlay-only features.
