from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fixtures import make_geonames_dump, make_jpeg, make_video  # noqa: E402

from photoatlas.config import load_config  # noqa: E402
from photoatlas.geocode import build_geonames_db  # noqa: E402

WROCLAW_KRZYKI = (51.0830, 17.0250)
SPLIT = (43.5081, 16.4402)
KRAKOW = (50.0614, 19.9366)


@pytest.fixture
def library(tmp_path: Path) -> Path:
    lib = tmp_path / "library"
    shared = lib / "photo"
    alice = lib / "homes" / "alice" / "Photos"
    bob = lib / "homes" / "bob" / "Photos"

    make_jpeg(shared / "2023" / "Wakacje Chorwacja" / "IMG_0001.jpg", taken="2023:07:15 12:34:56", lat=SPLIT[0], lon=SPLIT[1])
    make_jpeg(shared / "2023" / "Spacer" / "IMG_0002.jpg", taken="2023:05:01 09:00:00", lat=WROCLAW_KRZYKI[0], lon=WROCLAW_KRZYKI[1], color=(200, 80, 60))
    # Synology thumbnail for IMG_0002
    ea = shared / "2023" / "Spacer" / "@eaDir" / "IMG_0002.jpg"
    ea.mkdir(parents=True)
    (ea / "SYNOPHOTO_THUMB_SM.jpg").write_bytes(b"\xff\xd8synology-thumb\xff\xd9")
    # A photo inside @eaDir and #recycle must never be indexed
    make_jpeg(shared / "#recycle" / "deleted.jpg", taken="2020:01:01 00:00:00")
    make_jpeg(shared / "2023" / "Spacer" / "@eaDir" / "stray.jpg")
    (shared / "misc").mkdir(parents=True)
    from PIL import Image

    Image.new("RGB", (100, 80), (10, 10, 10)).save(shared / "misc" / "Screenshot 2022-03-04 at 10.11.12.png")
    (shared / "misc" / "notes.txt").write_text("not a photo")

    # Alice: live photo pair, a video with GPS, a private photo
    make_jpeg(alice / "MobileBackup" / "IMG_1002.JPG", taken="2023:08:01 10:10:10", lat=KRAKOW[0], lon=KRAKOW[1])
    make_video(
        alice / "MobileBackup" / "IMG_1002.MOV", duration=2.5,
        apple_location="+50.0614+019.9366+210.000/", apple_date="2023-08-01T10:10:10+0200",
    )
    make_video(
        alice / "MobileBackup" / "VID_20230802_101010.mp4", created_utc=datetime(2023, 8, 2, 8, 10, 10),
        duration=12.0, rotated=True, xyz="+50.0614+019.9366/",
    )
    make_jpeg(alice / "private_alice.jpg", taken="2021:12:24 18:00:00")

    make_jpeg(bob / "bob_secret.jpg", taken="2022:02:02 02:02:02", lat=WROCLAW_KRZYKI[0], lon=WROCLAW_KRZYKI[1])
    (lib / "homes" / "carol").mkdir(parents=True)  # no Photos folder -> no personal space
    return lib


@pytest.fixture
def geonames(tmp_path: Path) -> Path:
    cities, admin1, countries = make_geonames_dump(tmp_path / "geodump")
    out = tmp_path / "geonames.sqlite"
    build_geonames_db(cities, admin1, countries, out)
    return out


@pytest.fixture
def cfg(tmp_path: Path, library: Path, geonames: Path):
    toml = tmp_path / "photoatlas.toml"
    toml.write_text(
        f"""
data_dir = "data"
[library]
shared_dirs = ["{(library / 'photo').as_posix()}"]
homes_dir = "{(library / 'homes').as_posix()}"
timezone = "Europe/Warsaw"
[auth]
mode = "dev"
admins = ["alice"]
max_failures = 3
[auth.dev_users]
alice = "alice-pw"
bob = "bob-pw"
[geocode]
db_path = "{geonames.as_posix()}"
[ocr]
enabled = false
""",
        encoding="utf-8",
    )
    return load_config(toml)
