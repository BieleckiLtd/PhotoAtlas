# PhotoAtlas

Self-hosted photo map and OCR search browser for **Synology DSM 7.2+**. Browse your photos on a clustered **Places map**, search by **text visible in photos (OCR)**, place names, folders, filenames, and dates (diacritic-insensitive), and optionally enable **on-NAS AI visual search** in the UI. Native `.spk` package — **read-only** on your photo folders, signs in with existing DSM accounts (including 2FA).

| Places map | Photo viewer with OCR text highlight & mini-map |
| :---: | :---: |
| ![PhotoAtlas Places map view](docs/screenshots/map-view.png) | ![PhotoAtlas photo viewer with OCR match and mini-map](docs/screenshots/ocr-viewer.png) |

<sub>*Screenshots use public-domain (CC0) images from Wikimedia Commons.*</sub>

## Requirements

- **Synology DSM 7.2+** on a 64-bit Intel/AMD (**`x86_64`**) or 64-bit ARM (**`aarch64` / `armv8`**) NAS.
- **Self-contained package:** no Docker, Python, or root access needed (~250 MB disk space; +520 MB if you enable optional AI visual search).
- **Synology Photos is optional:** PhotoAtlas works with any shared folder and reuses Synology Photos' `@eaDir` thumbnails/video previews when present.
- **Offline by default:** scanning, reverse geocoding, and OCR run locally. Your browser loads OpenStreetMap tiles by default (configurable below); internet on the NAS is only used if you download the optional AI model.

## Install on Synology

1. **Add the PhotoAtlas package source** (one time; Package Center then also offers updates):
   **Package Center → Settings → Package Sources → Add:** Name `PhotoAtlas`, Location `https://photoatlas.bieleckiltd.workers.dev`.
   *(If your DSM has a **Trust Level** option under Settings → General, set it to **Any publisher**. Newer DSM versions don't have it.)*
2. **Install:** open the **Community** tab and click **Install** on **PhotoAtlas**. Package Center picks the right package for your NAS CPU, and there are no setup questions.

   *Or install manually:* download the `.spk` for your NAS CPU (`x86_64` or `aarch64`) from [GitHub Releases](https://github.com/BieleckiLtd/PhotoAtlas/releases) and use **Package Center → Manual Install**.
3. **Open:** click **Open** in Package Center or **PhotoAtlas** in the DSM Main Menu. You're signed in with your DSM account, like in Synology Photos. At `http://<your-NAS-IP>:8771` PhotoAtlas also uses your DSM sign-in if you're signed in to DSM in that browser; otherwise sign in with your DSM username, password and 2FA code.

PhotoAtlas finds your Synology Photos folders on its own: each user's Personal Space (`homes/<user>/Photos`) and the Shared Space (the `photo` shared folder, if you have one). It only reads them. If it isn't allowed to read a folder, the app names the folder and shows how to give access (also in [docs/DEPLOY.md](docs/DEPLOY.md#2-folder-access)). Everyone who can sign in sees the Shared Space.

- **HTTPS / Remote access (recommended):** Do not forward port `8771`. Create a reverse proxy in **Control Panel → Login Portal → Advanced → Reverse Proxy** pointing your HTTPS domain to `http://127.0.0.1:8771` (also required for iOS/Android PWA install).
- **Optional AI visual search:** Sign in as a DSM admin, open the **Settings** tab → **Search**, and switch on **Visual search** to download EmbeddingGemma 2 (~520 MB) locally. Text recognition has its own switch there too.

## Optional Advanced Settings

Edit `/var/packages/PhotoAtlas/var/photoatlas.toml` over SSH (preserved across upgrades), then **restart PhotoAtlas in Package Center**:

```toml
[server]
host = "127.0.0.1"                                       # bind localhost only if behind DSM Reverse Proxy
port = 8771
trusted_proxies = ["127.0.0.1", "::1"]                   # add your proxy IP if using an external reverse proxy
tile_url = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"  # swap in a self-hosted or custom tile server

[library]
shared_dirs = ["/volume1/photo"]                         # multiple folders allowed, or [] for personal spaces only
homes_dir = "/volume1/homes"                             # set "" to disable personal spaces
personal_subdir = "Photos"                               # <homes_dir>/<user>/<personal_subdir>
scan_interval_minutes = 30
timezone = ""                                            # IANA zone (e.g. "Europe/Warsaw") for video timestamps; "" = NAS zone
exclude_dirs = ["@eaDir", "#recycle", "#snapshot", "@tmp", ".@__thumb", "@Recycle"]

[auth]
allowed_users = []                                       # e.g. ["alice", "bob"]; empty = every DSM user
admins = []                                              # extra admins (DSM "administrators" group is always admin)
dsm_url = "auto"                                         # auto-detects local DSM port/HTTPS, or set e.g. "https://127.0.0.1:5001"
session_days = 30
cookie_secure = "auto"                                   # "auto" | "always" | "never"

[ocr]
enabled = true
threads = 1                                              # increase (e.g. 2–4) on faster CPUs
min_score = 0.6                                          # OCR confidence threshold (0.0–1.0)
max_side = 1600                                          # max image edge (px) passed to OCR

[semantic]
enabled = false                                          # also toggleable in the web UI
threads = 1
image_tokens = 70                                        # 70 | 140 | 280 (higher = more detail, ~2x slower per step)
unload_after_minutes = 30                                # free RAM when idle
```

**Maintenance CLI (SSH):** `sudo -u PhotoAtlas photoatlas {status|scan|rebuild-fts}` — logs and SQLite index are stored in `/var/packages/PhotoAtlas/var/`.

## License

[MIT](LICENSE) — uses [GeoNames](https://www.geonames.org) (CC BY 4.0), © [OpenStreetMap](https://www.openstreetmap.org/copyright), PaddleOCR/RapidOCR (Apache-2.0), and optional EmbeddingGemma 2 (Apache-2.0). See [docs/DEPLOY.md](docs/DEPLOY.md) for building `.spk` packages from source.
