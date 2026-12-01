# Installing PhotoAtlas on a Synology NAS

PhotoAtlas is packaged as a native **DSM 7.2+** package (`.spk`). It runs as its own
unprivileged system internal user (`PhotoAtlas`), accesses your photo folders **read-only**,
and stores its index, cache, optional models, and logs inside `/var/packages/PhotoAtlas/var`.

**Requirements:**
- Synology DSM **7.2 or newer** (glibc ≥ 2.28 required by ONNX Runtime)
- 64-bit Intel/AMD (`x86_64`) or 64-bit ARM (`armv8` / `aarch64`) NAS

## 1. Install the Package

- **From the PhotoAtlas package source** (recommended; Package Center then also offers updates):
  1. Open **Package Center → Settings → Package Sources → Add**. Enter Name `PhotoAtlas` and Location `https://photoatlas.bieleckiltd.workers.dev`.
     If your DSM has a **Trust Level** option under **Settings → General**, set it to **Any publisher**
     (PhotoAtlas isn't signed by Synology). Newer DSM versions, such as 7.4, don't have this option.
  2. Open the **Community** tab, find **PhotoAtlas** and click **Install**. Package Center picks the
     `x86_64` or `aarch64` package for your NAS.
- **Manual Install** (`.spk` from [GitHub Releases](https://github.com/BieleckiLtd/PhotoAtlas/releases) or built locally):
  open **Package Center → Manual Install** and select the `.spk` for your NAS architecture (`x86_64` or `aarch64`).

There are no setup questions. On first install PhotoAtlas looks for the Synology Photos folders on
every volume: each user's Personal Space `homes/<user>/Photos` and the Shared Space, the `photo`
shared folder (used only if it exists). The result is written to
`/var/packages/PhotoAtlas/var/photoatlas.toml` (see §6 to change it).

## 2. Folder Access

DSM 7 third-party packages run under an unprivileged system account (`PhotoAtlas`), and DSM gives
packages no way to grant themselves access to existing folders that works for user home folders.
PhotoAtlas therefore checks which folders it may read. If one is blocked, **Settings → Library**
(and an empty Library) name the folder and the steps below. Afterwards, click **Rescan library**.

- **A shared folder** (`photo`, or anything in `library.shared_dirs`):
  1. Open **Control Panel → Shared Folder**, select the folder → **Edit → Permissions**.
  2. Switch the dropdown from *Local users* to **System internal user**.
  3. Give **PhotoAtlas** **Read only** and click **Save**.
- **A user's Photos folder** (`homes/<user>/Photos`): permissions on the `homes` shared folder don't
  reach the users' own folders, so set them on the folder itself. In **File Station**, right-click
  the folder → **Properties → Permission → Create**, pick **System internal user → PhotoAtlas**,
  allow **Read**, apply it to sub-folders and files, and save.

## 3. Open PhotoAtlas

- Click **Open** in Package Center or **PhotoAtlas** in the DSM Main Menu. PhotoAtlas signs you in
  with your DSM session, like Synology Photos: no password form.
- At `http://<your-NAS-IP>:8771` PhotoAtlas first tries the same DSM sign-in (when you're signed in to
  DSM in that browser). Otherwise, and behind a reverse proxy, sign in with your **DSM username and
  password** (2FA / OTP is supported).
- How DSM sign-in works: the package's page on DSM (`/webman/3rdparty/PhotoAtlas/sso.html`) asks DSM
  which user is signed in (DSM's `authenticate.cgi`, which needs the session's SynoToken that only DSM's
  own pages can read) and hands PhotoAtlas a one-time ticket that is valid for 60 seconds. To turn it off,
  set `dsm_sso = false` under `[auth]` in the config (§6).
- PhotoAtlas automatically detects DSM's local HTTP/HTTPS port (including custom ports and forced-HTTPS DSM settings).

Each DSM user sees the shared space (if configured) plus their own `homes/<user>/Photos` folder.
The first scan starts automatically; text recognition (OCR) runs in the background at the
lowest CPU priority. Admins can switch it off under **Settings → Search**; text already found
stays searchable.

> **Shared space visibility:** PhotoAtlas does **not** replicate Synology Photos' per-folder Shared Space permissions. Any folder listed under `library.shared_dirs` is visible to **all** allowed PhotoAtlas users (`auth.allowed_users`, or every DSM user if empty). Leave `shared_dirs` empty if you only want per-user personal spaces (`homes/<user>/Photos`).

## 4. Network Security & HTTPS via DSM Reverse Proxy

PhotoAtlas listens on port `8771` (`8771/tcp` is registered in **Control Panel → Security → Firewall** with `port_forward="no"` so DSM will not recommend forwarding plain HTTP to the internet).

- **Local network (LAN):** `http://<your-NAS-IP>:8771` is intended for trusted local networks only. Do **not** expose port `8771` directly to the internet over plain HTTP.
- **Remote access / HTTPS (and iOS PWA installation):** Put PhotoAtlas behind DSM's built-in Reverse Proxy with TLS:
  1. Open **Control Panel → Login Portal → Advanced → Reverse Proxy → Create**.
  2. Point your HTTPS hostname/port to Destination `http://127.0.0.1:8771`.
  3. PhotoAtlas trusts `127.0.0.1` / `::1` for `X-Forwarded-Proto` and automatically marks session cookies `Secure` when accessed over HTTPS.

> **Map tile privacy:** When viewing the map, the browser loads map tiles directly from `https://tile.openstreetmap.org` by default (which sends your client IP and approximate map viewport tile coordinates to OpenStreetMap). To use a self-hosted or alternate tile server, edit `server.tile_url` in `/var/packages/PhotoAtlas/var/photoatlas.toml` and restart the package.

## 5. Optional: AI Visual Search

To keep the `.spk` lightweight (~190 MB), the AI visual search model is **opt-in**:

1. Sign in as a DSM administrator and open the **Settings** tab (bottom bar).
2. Under **Search**, switch on **Visual search** (about 520 MB download).
3. PhotoAtlas downloads the open-source EmbeddingGemma 2 (q8 ONNX) model from Hugging Face into
   `/var/packages/PhotoAtlas/var/models/embeddinggemma-2` and indexes photos in the background.
   The counter under the switch shows photos done / all photos.
4. You can switch it off at any time; the photos indexed so far are kept, so switching it on
   again picks up where it left off.

### Speeding up a big library with a PC

A low-power NAS needs roughly 40 s per photo for text recognition and 50 s for visual search, so an
existing library can take weeks. `tools/backfill.py` lets a PC on the same network do that work in
hours: it fetches batches of waiting photos over SSH, runs the same models on all CPU cores, and sends
the results back. Stop it at any time and run it again to continue.

1. On the NAS, allow your DSM user to run the two backfill commands as the package user
   (replace `<user>` with your user name):
   ```sh
   echo '<user> ALL=(PhotoAtlas) NOPASSWD: /var/packages/PhotoAtlas/target/bin/photoatlas backfill-export *, /var/packages/PhotoAtlas/target/bin/photoatlas backfill-import -' \
     | sudo tee /etc/sudoers.d/photoatlas-backfill && sudo chmod 440 /etc/sudoers.d/photoatlas-backfill
   ```
2. Turn on SSH (**Control Panel → Terminal & SNMP**). The PC must be able to sign in as that user,
   ideally with an SSH key.
3. On the PC (Windows, Python 3.12), get the source and the models once:
   ```powershell
   git clone https://github.com/BieleckiLtd/PhotoAtlas.git
   cd PhotoAtlas
   py -3.12 -m venv .venv
   .\.venv\Scripts\pip install -r backend\requirements.txt
   .\.venv\Scripts\python tools\fetch_ocr_models.py
   .\.venv\Scripts\python tools\fetch_embed_models.py
   ```
4. Run it (needs PhotoAtlas 1.0.1 or later on the NAS):
   ```powershell
   .\.venv\Scripts\python tools\backfill.py --ssh <user>@<nas-ip>
   ```

## 6. Configuration & Operations

| What | Location |
|---|---|
| Config | `/var/packages/PhotoAtlas/var/photoatlas.toml` (restart package after editing) |
| Logs | `/var/packages/PhotoAtlas/var/logs/photoatlas.log`, `ocr.log`, `embed.log`, `console.log` |
| Index | `/var/packages/PhotoAtlas/var/photoatlas.db` (SQLite) |
| Thumbnail cache | `/var/packages/PhotoAtlas/var/cache/` |
| Optional AI model | `/var/packages/PhotoAtlas/var/models/embeddinggemma-2/` |

CLI over SSH:
```sh
sudo -u PhotoAtlas photoatlas status
sudo -u PhotoAtlas photoatlas scan
sudo -u PhotoAtlas photoatlas rebuild-fts
```

## 7. Building, Releasing & Submitting to Synology Package Center

Build packages for both 64-bit architectures:
```powershell
.\.venv\Scripts\python tools\build_spk.py --arch x86_64 --build 1
.\.venv\Scripts\python tools\build_spk.py --arch aarch64 --build 1
```

### Publishing a release

The package source (`https://photoatlas.bieleckiltd.workers.dev`) is a small Cloudflare Worker in `tools/package-source/`.
It answers Package Center from `catalog.json` on the newest GitHub release and streams the `.spk`
files from that release. A release therefore needs the two packages plus `catalog.json`:

```powershell
$v = "1.0.1"; $out = "dist\release-$v"
.\.venv\Scripts\python tools\build_spk.py --arch x86_64 --out $out
.\.venv\Scripts\python tools\build_spk.py --arch aarch64 --skip-frontend --out $out
# changelog.txt: one plain-language line per change; it is shown in Package Center
.\.venv\Scripts\python tools\make_catalog.py (Get-ChildItem $out\*.spk) --tag "v$v" --changelog-file $out\changelog.txt --out $out\catalog.json
gh release create "v$v" (Get-ChildItem $out\*.spk) $out\catalog.json --title "PhotoAtlas $v" --notes-file notes.md
```

`make_catalog.py` refuses packages that contain anything from a private overlay. Package Center
sees the new version within about 5 minutes. To change the Worker itself:
`cd tools\package-source; npm test; npm run deploy` (after `npx wrangler login` once).

For Synology's official third-party Package Center submission:
- Apply via the [Synology Developer Portal](https://developer.synology.com/) and follow the DSM 7 Package Developer Guide.
- PhotoAtlas adheres to DSM 7 non-root privilege rules (`conf/privilege` `"run-as": "package"`), declarative `conf/resource` (`usr-local-linker` + `port-config`; no `data-share`: it would create a missing `photo` share, doesn't reach user home folders, and a share it can't create fails the install), `INFO` metadata (`adminprotocol`, `adminport`, `adminurl`, `checkport`, `maintainer_url`, `support_url`), DSM 7 `64×64` + `256×256` package icons, and ships root `LICENSE` and `THIRD_PARTY_NOTICES.txt` files.
- **Target verification:** Verify installation, start/stop/restart, DSM sign-in, and read-only indexing on DSM 7.2+ for both `x86_64` and `armv8` (`aarch64`) hardware before publishing a release.
