"""Write catalog.json for a PhotoAtlas release. The package-source Worker reads it.

    python tools/make_catalog.py dist/release-1.0.1/*.spk --tag v1.0.1 \
        --changelog-file dist/release-1.0.1/changelog.txt --out dist/release-1.0.1/catalog.json

Upload catalog.json to the GitHub release next to the .spk files. The Worker in
tools/package-source/ serves Package Center from the newest release's catalog.json.

The script also checks that each .spk is a public build:
- no app/photoatlas_personal in package.tgz
- the web UI was built without PHOTOATLAS_EXT
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tarfile
from pathlib import Path

# DSM INFO arch -> catalog key (the Worker maps the NAS platform to one of these)
ARCH_KEYS = {"x86_64": "x86_64", "armv8": "armv8"}
INFO_LINE = re.compile(r'^(\w+)="(.*)"$')


def read_info(spk: Path) -> dict[str, str]:
    with tarfile.open(spk, "r:") as tar:
        raw = tar.extractfile("INFO").read().decode("utf-8")
    info = {}
    for line in raw.splitlines():
        m = INFO_LINE.match(line.strip())
        if m:
            info[m.group(1)] = m.group(2)
    return info


def check_public(spk: Path) -> None:
    """Fail if the package contains the private overlay."""
    with tarfile.open(spk, "r:") as outer:
        inner = outer.extractfile("package.tgz")
        with tarfile.open(fileobj=inner, mode="r|gz") as pkg:
            for m in pkg:
                name = m.name.lstrip("./")
                if name.startswith("app/photoatlas_personal"):
                    raise SystemExit(f"{spk.name}: contains {name} (private overlay); rebuild with tools/build_spk.py")
                if name == "app/photoatlas/static/build.json":
                    meta = json.loads(pkg.extractfile(m).read())
                    if meta.get("ext"):
                        raise SystemExit(f"{spk.name}: web UI was built with PHOTOATLAS_EXT; rebuild with tools/build_spk.py")


def digests(path: Path) -> tuple[str, str]:
    md5, sha = hashlib.md5(), hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            md5.update(chunk)
            sha.update(chunk)
    return md5.hexdigest(), sha.hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spk", nargs="+", type=Path)
    ap.add_argument("--tag", required=True, help="GitHub release tag the .spk files are attached to, e.g. v1.0.1")
    ap.add_argument("--changelog-file", type=Path, help="plain-text changelog shown in Package Center (one item per line)")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    catalog: dict = {"tag": args.tag, "builds": {}}
    for spk in args.spk:
        info = read_info(spk)
        key = ARCH_KEYS.get(info.get("arch", ""))
        if not key:
            raise SystemExit(f"{spk.name}: unsupported arch {info.get('arch')!r}")
        if key in catalog["builds"]:
            raise SystemExit(f"{spk.name}: second package for {key}")
        check_public(spk)
        for field in ("package", "version"):
            if catalog.setdefault(field, info[field]) != info[field]:
                raise SystemExit(f"{spk.name}: {field} {info[field]!r} differs from {catalog[field]!r}")
        for field in ("displayname", "description", "maintainer", "maintainer_url", "support_url", "os_min_ver"):
            if info.get(field):
                catalog.setdefault(field, info[field])
        md5, sha256 = digests(spk)
        catalog["builds"][key] = {"file": spk.name, "size": spk.stat().st_size, "md5": md5, "sha256": sha256}
        print(f"{spk.name}: {key} {info['version']} md5={md5}")

    if args.changelog_file:
        lines = [ln.strip().lstrip("-*• ").strip() for ln in args.changelog_file.read_text(encoding="utf-8").splitlines()]
        catalog["changelog"] = "<br>".join(f"• {ln}" for ln in lines if ln)

    args.out.write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    sys.exit(main())
