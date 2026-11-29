from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

from fixtures import make_jpeg, make_video

from photoatlas.geocode import Geocoder
from photoatlas.metadata import date_from_filename, extract
from photoatlas.mp4meta import read_video_meta
from photoatlas.search import date_bound
from photoatlas.textnorm import build_match_query, date_search_text, fold


def test_fold_is_diacritic_insensitive():
    assert fold("Wrocław Łódź Straße Ærø Zażółć gęślą jaźń") == "wroclaw lodz strasse aero zazolc gesla jazn"


def test_match_query_is_safe_and_prefixed():
    assert build_match_query("Wrocław 2023-07") == '("wroclaw"* OR ocr : "wroctaw"*) AND "2023 07"*'
    assert build_match_query('foo" OR bar* NEAR(') == '"foo"* AND "or"* AND "bar"* AND "near"*'
    assert build_match_query("  ** ") is None


def test_ocr_l_variants():
    from photoatlas.textnorm import ocr_l_variants

    assert ocr_l_variants("glowny") == ["gtowny"]
    assert set(ocr_l_variants("boleslawiec")) == {"boteslawiec", "bolestawiec", "botestawiec"}
    assert len(ocr_l_variants("lll")) == 7 and len(ocr_l_variants("lllll")) == 6
    assert ocr_l_variants("krakow") == []


def test_date_search_text_has_polish_and_english_months():
    t = date_search_text("2023-07-15T12:00:00")
    for word in ("2023", "2023-07", "july", "lipiec", "lipca"):
        assert word in t


def test_date_bounds():
    assert date_bound("2023", False) < date_bound("2023-07", False) < date_bound("2023-07", True) < date_bound("2023", True)


def test_jpeg_exif_gps_and_date(tmp_path: Path):
    p = make_jpeg(tmp_path / "a.jpg", taken="2023:07:15 12:34:56", lat=51.1079, lon=-17.0385, size=(400, 300), orientation=6)
    m = extract(p, "image", p.stat().st_mtime)
    assert m.taken_at == datetime(2023, 7, 15, 12, 34, 56)
    assert m.date_source == "exif" and m.tz_offset == "+02:00"
    assert abs(m.lat - 51.1079) < 1e-4 and abs(m.lon + 17.0385) < 1e-4
    assert (m.width, m.height) == (300, 400)  # rotated by orientation 6
    assert m.camera == "Apple iPhone 15 Pro"


def test_heic_exif_and_thumbnail(tmp_path: Path):
    import pytest
    from PIL import Image

    from photoatlas.thumbs import generated_thumb

    im = Image.new("RGB", (800, 600), (30, 120, 200))
    ex = Image.Exif()
    ex[0x010F], ex[0x0110] = "Apple", "iPhone 15 Pro"
    ex.get_ifd(0x8769)[0x9003] = "2024:06:01 08:15:00"
    g = ex.get_ifd(0x8825)
    g[1], g[2], g[3], g[4] = "N", (51.0, 6.0, 30.0), "E", (17.0, 2.0, 15.0)
    p = tmp_path / "IMG_4242.HEIC"
    try:
        im.save(p, format="HEIF", exif=ex.tobytes(), quality=80)
    except Exception as exc:  # no HEIF encoder in this build
        pytest.skip(f"cannot write HEIC: {exc}")
    m = extract(p, "image", p.stat().st_mtime)
    assert m.taken_at == datetime(2024, 6, 1, 8, 15) and m.date_source == "exif"
    assert abs(m.lat - 51.10833) < 1e-4 and abs(m.lon - 17.0375) < 1e-4
    t = generated_thumb(tmp_path / "cache", 1, p.stat().st_mtime, p, "sm")
    assert Image.open(t).size == (320, 240)


def test_full_view_jpeg_heic_cache_and_prune(tmp_path: Path):
    import os
    import time
    import pytest
    from PIL import Image

    from photoatlas.thumbs import full_view_jpeg, remove_cached

    cache = tmp_path / "cache"
    p = tmp_path / "IMG_6457.HEIC"
    try:
        Image.new("RGB", (2000, 1500), (40, 110, 180)).save(p, format="HEIF", quality=80)
    except Exception as exc:
        pytest.skip(f"cannot write HEIC: {exc}")

    mtime = p.stat().st_mtime
    out = full_view_jpeg(cache, 42, mtime, p)
    assert out is not None and out.is_file()
    with Image.open(out) as rendered:
        assert rendered.format == "JPEG"
        assert rendered.size == (2000, 1500)  # full resolution, never downscaled to 1600px
    # Cache hit returns the same file
    assert full_view_jpeg(cache, 42, mtime, p) == out

    # Pruning drops oldest cached renders when budget is exceeded
    p2 = tmp_path / "IMG_6458.HEIC"
    Image.new("RGB", (2000, 1500), (180, 90, 40)).save(p2, format="HEIF", quality=80)
    os.utime(out, (time.time() - 100, time.time() - 100))
    out2 = full_view_jpeg(cache, 43, p2.stat().st_mtime, p2, max_cache_bytes=out.stat().st_size)
    assert out2 is not None and out2.is_file()
    assert not out.exists()

    remove_cached(cache, 43)
    assert not out2.exists()


def test_full_view_jpeg_transposes_rotated_tiff(tmp_path: Path):
    from PIL import Image

    from photoatlas.thumbs import full_view_jpeg

    p = tmp_path / "scan.tif"
    ex = Image.Exif()
    ex[0x0112] = 6  # 90 deg CW -> 400x200 becomes 200x400
    Image.new("RGB", (400, 200), (120, 60, 30)).save(p, format="TIFF", exif=ex.tobytes())
    out = full_view_jpeg(tmp_path / "cache", 7, p.stat().st_mtime, p)
    assert out is not None
    with Image.open(out) as rendered:
        assert rendered.size == (200, 400)


def test_filename_date_fallbacks(tmp_path: Path):
    assert date_from_filename("IMG_20230715_123456.jpg") == datetime(2023, 7, 15, 12, 34, 56)
    assert date_from_filename("PXL_20230102_030405123.jpg") == datetime(2023, 1, 2, 3, 4, 5)
    assert date_from_filename("Screenshot 2022-03-04 at 10.11.12.png") == datetime(2022, 3, 4)
    assert date_from_filename("holiday.jpg") is None


def test_video_meta_apple_keys(tmp_path: Path):
    p = make_video(tmp_path / "v.mov", duration=2.5, apple_location="+50.0614+019.9366+210.000/", apple_date="2023-08-01T10:10:10+0200")
    with open(p, "rb") as fh:
        vm = read_video_meta(fh)
    assert vm.created_local == datetime(2023, 8, 1, 10, 10, 10) and vm.tz_offset == "+02:00"
    assert abs(vm.lat - 50.0614) < 1e-6 and abs(vm.lon - 19.9366) < 1e-6 and vm.alt == 210.0
    assert vm.duration == 2.5 and (vm.width, vm.height) == (1920, 1080)


def test_video_meta_xyz_rotation_and_utc(tmp_path: Path):
    p = make_video(tmp_path / "v.mp4", created_utc=datetime(2023, 8, 2, 8, 10, 10), duration=12, rotated=True, xyz="-33.8688+151.2093/", moov_last=False)
    m = extract(p, "video", p.stat().st_mtime, "Europe/Warsaw")
    assert m.taken_at == datetime(2023, 8, 2, 10, 10, 10)  # UTC+2 in summer
    assert (m.width, m.height) == (1080, 1920)
    assert abs(m.lat + 33.8688) < 1e-6 and m.duration == 12


def test_garbage_files_do_not_crash(tmp_path: Path):
    p = tmp_path / "broken.mov"
    p.write_bytes(b"\x00\x00\x00\x01moov" + b"\xff" * 50)
    m = extract(p, "video", 1_700_000_000)
    assert m.date_source == "mtime"
    with open(p, "rb") as fh:
        read_video_meta(fh)
    read_video_meta(io.BytesIO(b""))


def test_geocoder_district_and_city(geonames: Path):
    g = Geocoder(geonames)
    p = g.lookup(51.0830, 17.0250)
    assert p.name == "Krzyki" and p.city == "Wrocław" and p.country == "Poland"
    assert "Breslau" in p.names and "Polska" in p.names and "Wroclaw" in p.names
    assert "WRO" not in p.names.split()
    p = g.lookup(43.5081, 16.4402)
    assert p.name == "Split" and p.city is None and p.country == "Croatia"
    assert g.lookup(0.0, -30.0) is None  # middle of the Atlantic
