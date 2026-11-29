"""Download GeoNames dumps and build resources/geonames.sqlite (offline reverse geocoding).

    python tools/fetch_geonames.py            # cities with population >= 1000 (~170k places, ~25 MB db)
    python tools/fetch_geonames.py --min 500  # more villages (~230k places)

Data: GeoNames (https://www.geonames.org), CC BY 4.0.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from photoatlas.geocode import build_geonames_db  # noqa: E402

BASE = "https://download.geonames.org/export/dump/"


def fetch(url: str, dest: Path) -> Path:
    print(f"downloading {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "PhotoAtlas-build/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as fh:
        while chunk := r.read(1 << 20):
            fh.write(chunk)
    return dest


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min", type=int, default=1000, choices=[500, 1000, 5000, 15000])
    ap.add_argument("--out", default=str(ROOT / "resources" / "geonames.sqlite"))
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        z = fetch(f"{BASE}cities{args.min}.zip", tmp / "cities.zip")
        with zipfile.ZipFile(z) as zf:
            zf.extract(f"cities{args.min}.txt", tmp)
        admin1 = fetch(f"{BASE}admin1CodesASCII.txt", tmp / "admin1.txt")
        countries = fetch(f"{BASE}countryInfo.txt", tmp / "countryInfo.txt")
        n = build_geonames_db(tmp / f"cities{args.min}.txt", admin1, countries, out)
    print(f"wrote {n} places -> {out} ({out.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
