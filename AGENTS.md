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
