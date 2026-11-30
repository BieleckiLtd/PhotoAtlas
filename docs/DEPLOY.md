# Installing PhotoAtlas on a Synology NAS

PhotoAtlas is packaged as a native **DSM 7.2+** package (`.spk`). It runs as its own
unprivileged system internal user (`PhotoAtlas`), accesses your photo folders **read-only**,
and stores its index, cache, optional models, and logs inside `/var/packages/PhotoAtlas/var`.

**Requirements:**
- Synology DSM **7.2 or newer** (glibc ≥ 2.28 required by ONNX Runtime)
- 64-bit Intel/AMD (`x86_64`) or 64-bit ARM (`armv8` / `aarch64`) NAS

## 1. Install the Package

- **From Package Center** (once published): search for **PhotoAtlas** and click **Install**.
- **Manual Install** (`.spk` from GitHub Releases or built locally):
  1. Open **Package Center → Manual Install** and select the `.spk` for your NAS architecture (`x86_64` or `aarch64`).
  2. In the setup wizard, verify your **Homes folder** (default `/volume1/homes`) and optional **Shared space folder** (default `/volume1/photo`).

## 2. Grant Read-Only Access to Photo Folders

Because DSM 7 third-party packages run under an unprivileged system account (`PhotoAtlas`),
make sure it has **Read-only** access to your photo shared folders:

1. Open **Control Panel → Shared Folder**.
2. Select `photo` (and `homes`, if personal spaces aren't already readable) → **Edit → Permissions**.
3. Switch the dropdown from *Local users* to **System internal user**.
4. Give **PhotoAtlas** **Read-only** permission and click **Save**.

## 3. Open PhotoAtlas

- Click **Open** in Package Center, click **PhotoAtlas** in the DSM Main Menu, or open:
  `http://<your-NAS-IP>:8771`
- Sign in with your normal **Synology DSM username and password** (2FA / OTP is supported).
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
2. On the PC (from a source checkout with the models fetched by `tools/fetch_ocr_models.py` and
   `tools/fetch_embed_models.py`):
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

## 7. Building & Submitting to Synology Package Center

Build packages for both 64-bit architectures:
```powershell
.\.venv\Scripts\python tools\build_spk.py --arch x86_64 --build 1
.\.venv\Scripts\python tools\build_spk.py --arch aarch64 --build 1
```

For Synology's official third-party Package Center submission:
- Apply via the [Synology Developer Portal](https://developer.synology.com/) and follow the DSM 7 Package Developer Guide.
- PhotoAtlas adheres to DSM 7 non-root privilege rules (`conf/privilege` `"run-as": "package"`), declarative `conf/resource` (`usr-local-linker` + `port-config`), `INFO` metadata (`adminprotocol`, `adminport`, `adminurl`, `checkport`, `maintainer_url`, `support_url`), DSM 7 `64×64` + `256×256` package icons, and ships root `LICENSE` and `THIRD_PARTY_NOTICES.txt` files.
- **Target verification:** Verify installation, start/stop/restart, DSM sign-in, and read-only indexing on DSM 7.2+ for both `x86_64` and `armv8` (`aarch64`) hardware before publishing a release.
