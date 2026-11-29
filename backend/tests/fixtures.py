"""Builders for synthetic test media: JPEGs with EXIF/GPS, MOV/MP4 files, GeoNames dumps."""

from __future__ import annotations

import struct
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

MAC_EPOCH_OFFSET = 2082844800


def _dms(value: float) -> tuple[float, float, float]:
    value = abs(value)
    d = int(value)
    m = int((value - d) * 60)
    s = round((value - d - m / 60) * 3600, 4)
    return (float(d), float(m), s)


def make_jpeg(
    path: Path,
    *,
    taken: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    make: str = "Apple",
    model: str = "iPhone 15 Pro",
    size: tuple[int, int] = (640, 480),
    color=(90, 140, 200),
    orientation: int | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, color)
    exif = Image.Exif()
    exif[0x010F] = make
    exif[0x0110] = model
    if orientation:
        exif[0x0112] = orientation
    if taken:
        sub = exif.get_ifd(0x8769)
        sub[0x9003] = taken
        sub[0x9011] = "+02:00"
    if lat is not None and lon is not None:
        gps = exif.get_ifd(0x8825)
        gps[1] = "N" if lat >= 0 else "S"
        gps[2] = _dms(lat)
        gps[3] = "E" if lon >= 0 else "W"
        gps[4] = _dms(lon)
    im.save(path, "JPEG", exif=exif, quality=80)
    return path


def box(typ: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), typ) + payload


def make_video(
    path: Path,
    *,
    created_utc: datetime | None = None,
    duration: float = 2.0,
    size: tuple[int, int] = (1920, 1080),
    rotated: bool = False,
    xyz: str | None = None,
    apple_location: str | None = None,
    apple_date: str | None = None,
    moov_last: bool = True,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    created = int(created_utc.replace(tzinfo=timezone.utc).timestamp()) + MAC_EPOCH_OFFSET if created_utc else 0
    timescale = 600
    mvhd = box(b"mvhd", b"\0\0\0\0" + struct.pack(">IIII", created, created, timescale, int(duration * timescale)) + b"\0" * 80)
    if rotated:
        matrix = [0, 0x10000, 0, -0x10000, 0, 0, 0, 0, 0x40000000]
    else:
        matrix = [0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000]
    tkhd = box(
        b"tkhd",
        b"\0\0\0\x07"
        + struct.pack(">IIIII", created, created, 1, 0, int(duration * timescale))
        + b"\0" * 8
        + struct.pack(">hhhh", 0, 0, 0, 0)
        + struct.pack(">9i", *matrix)
        + struct.pack(">II", size[0] << 16, size[1] << 16),
    )
    children = mvhd + box(b"trak", tkhd)
    if xyz:
        s = xyz.encode()
        children += box(b"udta", box(b"\xa9xyz", struct.pack(">HH", len(s), 0x15C7) + s))
    keys, values = [], []
    if apple_location:
        keys.append(b"com.apple.quicktime.location.ISO6709")
        values.append(apple_location.encode())
    if apple_date:
        keys.append(b"com.apple.quicktime.creationdate")
        values.append(apple_date.encode())
    if keys:
        keys_payload = b"\0\0\0\0" + struct.pack(">I", len(keys)) + b"".join(
            struct.pack(">I", 8 + len(k)) + b"mdta" + k for k in keys
        )
        ilst_payload = b"".join(
            box(struct.pack(">I", i + 1), box(b"data", struct.pack(">II", 1, 0) + v)) for i, v in enumerate(values)
        )
        hdlr = box(b"hdlr", b"\0" * 8 + b"mdta" + b"\0" * 13)
        children += box(b"meta", hdlr + box(b"keys", keys_payload) + box(b"ilst", ilst_payload))
    moov = box(b"moov", children)
    ftyp = box(b"ftyp", b"qt  \0\0\0\0qt  ")
    mdat = box(b"mdat", b"\0" * 2048)
    path.write_bytes(ftyp + (mdat + moov if moov_last else moov + mdat))
    return path


CITIES = [
    # id, name, ascii, alternates, lat, lon, fcode, cc, admin1, population
    (3081368, "Wrocław", "Wroclaw", "Breslau,Vratislavia,Wroclaw,WRO,Вроцлав", 51.1, 17.03333, "PPLA", "PL", "72", 634893),
    (12047657, "Krzyki", "Krzyki", "", 51.0827, 17.0244, "PPLX", "PL", "72", 12993),
    (3196359, "Split", "Split", "Spalato,Splitum", 43.50891, 16.43915, "PPLA", "HR", "15", 160577),
    (3094802, "Kraków", "Krakow", "Cracow,Krakau,Cracovia", 50.06143, 19.93658, "PPLA", "PL", "77", 755050),
    (756135, "Warsaw", "Warsaw", "Varsovie,Warszawa,Warschau,WAW", 52.22977, 21.01178, "PPLC", "PL", "78", 1702139),
]


def make_geonames_dump(d: Path) -> tuple[Path, Path, Path]:
    d.mkdir(parents=True, exist_ok=True)
    cities = d / "cities.txt"
    lines = []
    for gid, name, ascii_, alt, lat, lon, fcode, cc, a1, pop in CITIES:
        cols = [str(gid), name, ascii_, alt, str(lat), str(lon), "P", fcode, cc, "", a1, "", "", "", str(pop), "", "100", "Europe/Warsaw", "2024-01-01"]
        lines.append("\t".join(cols))
    cities.write_text("\n".join(lines) + "\n", encoding="utf-8")
    admin1 = d / "admin1.txt"
    admin1.write_text(
        "PL.72\tLower Silesia\tLower Silesia\t3337492\nPL.77\tLesser Poland\tLesser Poland\t858785\n"
        "PL.78\tMasovia\tMasovia\t858787\nHR.15\tSplit-Dalmatia\tSplit-Dalmatia\t3337532\n",
        encoding="utf-8",
    )
    countries = d / "countries.txt"
    countries.write_text(
        "#ISO\tISO3\tnum\tfips\tCountry\n"
        "PL\tPOL\t616\tPL\tPoland\tWarsaw\nHR\tHRV\t191\tHR\tCroatia\tZagreb\n",
        encoding="utf-8",
    )
    return cities, admin1, countries
