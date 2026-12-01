"""Build the PhotoAtlas Synology package (.spk) for DSM 7 (Package Center compatible).

    python tools/build_spk.py --arch x86_64
    python tools/build_spk.py --arch aarch64

What goes into the package (``package.tgz`` inside the .spk):

    python/        portable CPython (python-build-standalone, glibc >= 2.17)
    python/lib/python3.X/site-packages/   runtime wheels for the NAS platform
    app/photoatlas the application (incl. the built web UI)
    resources/     OCR models + GeoNames database (no internet needed at runtime;
                   optional AI visual search models are downloaded on demand if opted in)
    conf/          DSM firewall / port-forwarding service definition (PhotoAtlas.sc)
    ui/            DSM main-menu entry + DSM sign-in page (sso.html/sso.cgi)
    bin/photoatlas CLI wrapper (linked to /usr/local/bin)

Everything is assembled with ``tarfile`` so file modes and symlinks are correct
even when building on Windows.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
SPK = ROOT / "spk"
BUILD = ROOT / "build"
CACHE = BUILD / "cache"
sys.path.insert(0, str(ROOT / "backend"))

from photoatlas import __version__  # noqa: E402

ARCHES = {
    # our name: (python-build-standalone triple, wheel arch, DSM INFO arch)
    "x86_64": ("x86_64-unknown-linux-gnu", "x86_64", "x86_64"),
    "aarch64": ("aarch64-unknown-linux-gnu", "aarch64", "armv8"),
}
PBS_API = "https://api.github.com/repos/astral-sh/python-build-standalone/releases/latest"
DEFAULT_REPO_URL = "https://github.com/BieleckiLtd/PhotoAtlas"
SCRIPTS = ["preinst", "postinst", "preuninst", "postuninst", "preupgrade", "postupgrade", "start-stop-status"]


def log(msg: str) -> None:
    print(f"[build_spk] {msg}", flush=True)


def http_get(url: str, accept: str | None = None) -> bytes:
    headers = {"User-Agent": "PhotoAtlas-build/1.0"}
    if accept:
        headers["Accept"] = accept
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=300) as r:
        return r.read()


def fetch_python(triple: str, pyver: str) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = sorted(CACHE.glob(f"cpython-{pyver}.*-{triple}-install_only_stripped.tar.gz"))
    if cached:
        return cached[-1]
    log("looking up the latest python-build-standalone release")
    rel = json.loads(http_get(PBS_API, "application/vnd.github+json"))
    suffix = f"-{triple}-install_only_stripped.tar.gz"
    assets = [a for a in rel["assets"] if a["name"].startswith(f"cpython-{pyver}.") and a["name"].endswith(suffix)]
    if not assets:
        raise SystemExit(f"No python-build-standalone asset for {pyver} {triple}")
    asset = sorted(assets, key=lambda a: a["name"])[-1]
    dest = CACHE / asset["name"]
    log(f"downloading {asset['name']} ({asset['size'] / 1e6:.0f} MB)")
    dest.write_bytes(http_get(asset["browser_download_url"]))
    return dest


def build_frontend() -> None:
    fe = ROOT / "frontend"
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        raise SystemExit("npm not found (needed to build the web UI); use --skip-frontend if it is already built")
    env = dict(os.environ)
    env.pop("PHOTOATLAS_EXT", None)
    if not (fe / "node_modules").is_dir():
        subprocess.run([npm, "ci"], cwd=fe, env=env, check=True)
    subprocess.run([npm, "run", "build"], cwd=fe, env=env, check=True)


def pip_install(
    target: Path,
    wheel_arch: str,
    glibc: str,
    pyver: str,
    extra_requirements: list[Path] | None = None,
) -> None:
    major, minor = (int(x) for x in glibc.split("."))
    platforms = ["manylinux2014_" + wheel_arch] + [f"manylinux_2_{m}_{wheel_arch}" for m in range(17, minor + 1)]
    cmd = [
        sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
        "--target", str(target), "--only-binary=:all:", "--implementation", "cp",
        "--python-version", pyver, "--no-compile",
        "-r", str(ROOT / "backend" / "requirements.txt"),
    ]
    for req in extra_requirements or ():
        cmd += ["-r", str(req)]
    for p in platforms:
        cmd += ["--platform", p]
    log(f"installing wheels for {wheel_arch}, glibc <= {glibc}")
    subprocess.run(cmd, check=True)


def resolved_versions(site: Path) -> str:
    lines = []
    for d in sorted(site.glob("*.dist-info")):
        name, _, ver = d.name[: -len(".dist-info")].rpartition("-")
        lines.append(f"{name}=={ver}")
    return "\n".join(lines) + "\n"


class TarBuilder:
    def __init__(self, path: Path, fmt=tarfile.GNU_FORMAT, compress: bool = True):
        if compress:
            self.tar = tarfile.open(path, "w:gz", format=fmt, compresslevel=6)
        else:
            self.tar = tarfile.open(path, "w", format=fmt)
        self.size = 0
        self.mtime = int(time.time())

    def add_file(self, name: str, path: Path, mode: int = 0o644) -> None:
        ti = tarfile.TarInfo(name)
        ti.size, ti.mode, ti.mtime = path.stat().st_size, mode, self.mtime
        ti.uname = ti.gname = "root"
        with open(path, "rb") as fh:
            self.tar.addfile(ti, fh)
        self.size += ti.size

    def add_bytes(self, name: str, data: bytes, mode: int = 0o644) -> None:
        ti = tarfile.TarInfo(name)
        ti.size, ti.mode, ti.mtime = len(data), mode, self.mtime
        ti.uname = ti.gname = "root"
        self.tar.addfile(ti, io.BytesIO(data))
        self.size += len(data)

    def add_dir(self, name: str) -> None:
        ti = tarfile.TarInfo(name)
        ti.type, ti.mode, ti.mtime = tarfile.DIRTYPE, 0o755, self.mtime
        self.tar.addfile(ti)

    def add_tree(
        self,
        src: Path,
        prefix: str,
        exec_dirs: tuple[str, ...] = (),
        skip: Callable[[str], bool] | None = None,
    ) -> None:
        for p in sorted(src.rglob("*")):
            if p.is_symlink():
                raise SystemExit(f"Refusing to package symlink inside build tree: {p}")
            rel = p.relative_to(src).as_posix()
            if "__pycache__" in rel.split("/") or p.suffix in (".pyc", ".pyo"):
                continue
            if skip is not None and skip(rel):
                continue
            name = f"{prefix}/{rel}" if prefix else rel
            if p.is_dir():
                self.add_dir(name)
            else:
                mode = 0o755 if any(rel.startswith(d) for d in exec_dirs) else 0o644
                self.add_bytes(name, p.read_bytes(), mode)

    def add_tar_members(self, src_tgz: Path, skip=lambda name: False) -> None:
        with tarfile.open(src_tgz, "r:gz") as src:
            for m in src:
                if skip(m.name):
                    continue
                m.uname = m.gname = "root"
                m.uid = m.gid = 0
                if m.isfile():
                    self.tar.addfile(m, src.extractfile(m))
                    self.size += m.size
                else:
                    self.tar.addfile(m)

    def close(self) -> None:
        self.tar.close()


def _skip_embed_models(rel: str) -> bool:
    return rel == "models/embeddinggemma-2" or rel.startswith("models/embeddinggemma-2/")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arch", choices=sorted(ARCHES), default="x86_64")
    ap.add_argument("--glibc", default="2.36", help="glibc of the NAS (ldd --version): DSM 7.2 = 2.36; onnxruntime needs >= 2.28")
    ap.add_argument("--python", default="3.12", help="CPython minor version to bundle")
    ap.add_argument("--repo-url", default=DEFAULT_REPO_URL, help="GitHub repository URL for INFO maintainer_url/support_url")
    ap.add_argument("--build", type=int, default=1, help="package build number")
    ap.add_argument("--skip-frontend", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "dist"))
    args = ap.parse_args()

    triple, wheel_arch, dsm_arch = ARCHES[args.arch]
    version = f"{__version__}-{args.build:04d}"

    if not args.skip_frontend:
        build_frontend()
    static_dir = ROOT / "backend" / "photoatlas" / "static"
    if not (static_dir / "index.html").is_file():
        raise SystemExit("web UI not built (backend/photoatlas/static missing)")
    build_json = static_dir / "build.json"
    if build_json.is_file():
        meta = json.loads(build_json.read_text(encoding="utf-8"))
        if meta.get("ext"):
            raise SystemExit(
                "backend/photoatlas/static was built with PHOTOATLAS_EXT; rebuild without --skip-frontend"
            )
    res = ROOT / "resources"
    if not (res / "geonames.sqlite").is_file():
        raise SystemExit("resources/geonames.sqlite missing: run tools/fetch_geonames.py")
    if not list((res / "models").glob("*.onnx")):
        raise SystemExit("resources/models missing: run tools/fetch_ocr_models.py")

    py_tgz = fetch_python(triple, args.python)
    BUILD.mkdir(exist_ok=True)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=BUILD) as td:
        tmp = Path(td)
        site = tmp / "site-packages"
        pip_install(site, wheel_arch, args.glibc, args.python)
        # rapidocr ships default models we do not use (ours live in resources/models)
        for f in (site / "rapidocr" / "models").glob("*.onnx"):
            f.unlink()

        log("assembling package.tgz")
        pkg_tgz = tmp / "package.tgz"
        tb = TarBuilder(pkg_tgz)
        tb.add_tar_members(py_tgz, skip=lambda n: "/test/" in n or "/idlelib/" in n or "/tkinter/" in n or "/ensurepip/" in n)
        tb.add_tree(site, f"python/lib/python{args.python}/site-packages")
        tb.add_dir("app")
        tb.add_tree(ROOT / "backend" / "photoatlas", "app/photoatlas")
        tb.add_bytes("app/photoatlas/_build.txt", f"{version}\n".encode())
        tb.add_bytes("app/requirements.lock", resolved_versions(site).encode())
        tb.add_bytes("app/photoatlas.toml.in", (SPK / "package" / "app" / "photoatlas.toml.in").read_bytes().replace(b"\r\n", b"\n"))
        # Optional semantic search models are downloaded on demand inside the app if opted in.
        tb.add_tree(res, "resources", skip=_skip_embed_models)
        tb.add_dir("bin")
        tb.add_bytes("bin/photoatlas", (SPK / "package" / "bin" / "photoatlas").read_bytes().replace(b"\r\n", b"\n"), 0o755)
        tb.add_dir("conf")
        tb.add_bytes("conf/PhotoAtlas.sc", (SPK / "package" / "conf" / "PhotoAtlas.sc").read_bytes().replace(b"\r\n", b"\n"))
        tb.add_dir("ui")
        tb.add_tree(SPK / "package" / "ui" / "images", "ui/images")
        tb.add_bytes("ui/config", (SPK / "package" / "ui" / "config.in").read_bytes().replace(b"\r\n", b"\n"))
        # DSM sign-in page, served by DSM at /webman/3rdparty/PhotoAtlas/ (see photoatlas/dsm_sso.py)
        for name, mode in (("sso.html", 0o644), ("sso.js", 0o644), ("sso.cgi", 0o755)):
            tb.add_bytes(f"ui/{name}", (SPK / "package" / "ui" / name).read_bytes().replace(b"\r\n", b"\n"), mode)
        if (ROOT / "THIRD_PARTY_NOTICES.txt").is_file():
            tb.add_bytes(
                "THIRD_PARTY_NOTICES.txt",
                (ROOT / "THIRD_PARTY_NOTICES.txt").read_bytes().replace(b"\r\n", b"\n"),
            )
        extract_kb = tb.size // 1024 + 1
        tb.close()

        checksum = hashlib.md5(pkg_tgz.read_bytes()).hexdigest()
        repo_url = args.repo_url.rstrip("/")
        info = (
            (SPK / "INFO.in").read_text(encoding="utf-8")
            .replace("@VERSION@", version)
            .replace("@ARCH@", dsm_arch)
            .replace("@REPO_URL@", repo_url)
            .replace("@CHECKSUM@", checksum)
            .replace("@EXTRACTSIZE@", str(extract_kb))
        )

        spk_path = out_dir / f"PhotoAtlas-{args.arch}-{version}.spk"
        log(f"writing {spk_path.name}")
        st = TarBuilder(spk_path, fmt=tarfile.USTAR_FORMAT, compress=False)
        st.add_bytes("INFO", info.encode())
        if (ROOT / "LICENSE").is_file():
            st.add_bytes("LICENSE", (ROOT / "LICENSE").read_bytes().replace(b"\r\n", b"\n"))
        if (ROOT / "THIRD_PARTY_NOTICES.txt").is_file():
            st.add_bytes(
                "THIRD_PARTY_NOTICES.txt",
                (ROOT / "THIRD_PARTY_NOTICES.txt").read_bytes().replace(b"\r\n", b"\n"),
            )
        st.add_file("package.tgz", pkg_tgz)
        st.add_dir("scripts")
        for name in SCRIPTS:
            src = SPK / "scripts" / name
            body = src.read_bytes().replace(b"\r\n", b"\n") if src.is_file() else b"#!/bin/sh\nexit 0\n"
            st.add_bytes(f"scripts/{name}", body, 0o755)
        st.add_dir("conf")
        for name in ("privilege", "resource"):
            st.add_bytes(f"conf/{name}", (SPK / "conf" / name).read_bytes())
        # No install wizard: postinst finds the photo folders itself.
        for icon in ("PACKAGE_ICON.PNG", "PACKAGE_ICON_256.PNG"):
            st.add_bytes(icon, (SPK / icon).read_bytes())
        st.close()

    log(f"done: {spk_path} ({spk_path.stat().st_size / 1e6:.0f} MB, unpacked {extract_kb / 1024:.0f} MB)")


if __name__ == "__main__":
    main()
