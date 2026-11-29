"""Generate a fake Synology-style photo library for local development.

    python tools/make_sample_library.py [dev/library]

Creates   <out>/photo/...                 (shared space)
          <out>/homes/demo/Photos/...     (personal space of user "demo")
          <out>/homes/anna/Photos/...     (personal space of user "anna")
with JPEGs carrying EXIF dates + GPS, some showing readable signs (for OCR),
a Live Photo pair and a short video.
"""

from __future__ import annotations

import random
import struct
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]

PLACES = [
    ("Wrocław", 51.1100, 17.0320, ["Rynek", "Dworzec Wrocław Główny", "Ulica Świdnicka", "Hala Stulecia"]),
    ("Kraków", 50.0617, 19.9373, ["Rynek Główny", "Sukiennice", "Kawiarnia Pod Aniołami", "Wawel"]),
    ("Warszawa", 52.2297, 21.0122, ["Pałac Kultury", "Muzeum Narodowe", "Nowy Świat"]),
    ("Gdańsk", 54.3520, 18.6466, ["Długi Targ", "Żuraw", "Fontanna Neptuna"]),
    ("Sopot", 54.4416, 18.5601, ["Plaża Sopot", "Molo", "Lody Włoskie"]),
    ("Zakopane", 49.2992, 19.9496, ["Krupówki", "Gubałówka", "Schronisko"]),
    ("Poznań", 52.4064, 16.9252, ["Stary Rynek", "Koziołki"]),
    ("Split", 43.5081, 16.4402, ["Riva", "Plaža Bačvice", "Konoba"]),
    ("Dubrovnik", 42.6507, 18.0944, ["Stradun", "Gradske Zidine"]),
    ("Roma", 41.9028, 12.4964, ["Gelateria", "Farmacia", "Trattoria da Mario"]),
    ("Barcelona", 41.3851, 2.1734, ["La Rambla", "Mercat de la Boqueria"]),
    ("Berlin", 52.5200, 13.4050, ["Bäckerei", "U-Bahn Alexanderplatz"]),
    ("Praha", 50.0755, 14.4378, ["Karlův most", "Pivnice"]),
    ("Wien", 48.2082, 16.3738, ["Kaffeehaus", "Stephansplatz"]),
    ("Lisboa", 38.7223, -9.1393, ["Pastelaria", "Elevador de Santa Justa"]),
]
SIGNS = ["APTEKA", "Zakaz parkowania", "Pizzeria Napoli", "EXIT", "Kantor", "Sklep spożywczy", "Otwarte 24h"]


def font(size: int, bold: bool = True) -> ImageFont.ImageFont:
    for name in (("arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else ("arial.ttf", "DejaVuSans.ttf")):
        for d in ("C:/Windows/Fonts", "/usr/share/fonts/truetype/dejavu", "/Library/Fonts"):
            p = Path(d) / name
            if p.exists():
                return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size)


def scene(rng: random.Random, sign: str | None) -> Image.Image:
    w, h = 1600, 1200
    im = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(im)
    sky_top = (rng.randint(40, 120), rng.randint(110, 180), rng.randint(200, 255))
    sky_bot = (min(255, sky_top[0] + 90), min(255, sky_top[1] + 60), 255)
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(sky_top, sky_bot)))
    # hills / buildings
    base = rng.randint(650, 850)
    for _ in range(rng.randint(3, 7)):
        x = rng.randint(-200, w)
        bw = rng.randint(200, 500)
        top = base - rng.randint(80, 400)
        col = tuple(rng.randint(60, 200) for _ in range(3))
        if rng.random() < 0.5:
            d.rectangle([x, top, x + bw, h], fill=col)
            for wy in range(top + 30, base, 70):
                for wx in range(x + 20, x + bw - 30, 60):
                    d.rectangle([wx, wy, wx + 28, wy + 38], fill=(240, 230, 170))
        else:
            d.polygon([(x, h), (x + bw // 2, top), (x + bw, h)], fill=col)
    d.rectangle([0, base + 200, w, h], fill=(rng.randint(60, 110), rng.randint(110, 150), rng.randint(50, 90)))
    im = im.filter(ImageFilter.GaussianBlur(1.2))
    if sign:
        d = ImageDraw.Draw(im)
        f = font(92)
        tw = d.textlength(sign, font=f)
        x0 = (w - tw) / 2 - 50
        y0 = rng.randint(220, 420)
        bg = rng.choice([(255, 255, 255), (20, 90, 40), (180, 20, 30), (20, 40, 120)])
        fg = (0, 0, 0) if bg == (255, 255, 255) else (255, 255, 255)
        d.rounded_rectangle([x0, y0, x0 + tw + 100, y0 + 170], radius=18, fill=bg, outline=(40, 40, 40), width=6)
        d.text((x0 + 50, y0 + 32), sign, font=f, fill=fg)
    return im


def exif_for(dt: datetime, lat: float | None, lon: float | None, rng: random.Random) -> Image.Exif:
    def dms(v):
        v = abs(v)
        deg = int(v)
        m = int((v - deg) * 60)
        return (float(deg), float(m), round((v - deg - m / 60) * 3600, 3))

    ex = Image.Exif()
    ex[0x010F] = "Apple"
    ex[0x0110] = rng.choice(["iPhone 13", "iPhone 15 Pro", "iPhone 12 mini"])
    sub = ex.get_ifd(0x8769)
    sub[0x9003] = dt.strftime("%Y:%m:%d %H:%M:%S")
    sub[0x9011] = "+02:00"
    if lat is not None:
        gps = ex.get_ifd(0x8825)
        gps[1], gps[2] = ("N" if lat >= 0 else "S"), dms(lat)
        gps[3], gps[4] = ("E" if lon >= 0 else "W"), dms(lon)
    return ex


def box(typ: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), typ) + payload


def fake_mov(path: Path, dt: datetime, lat: float, lon: float, duration: float) -> None:
    """Metadata-only QuickTime file (not playable) — enough to exercise indexing."""
    created = int(dt.replace(tzinfo=timezone.utc).timestamp()) + 2082844800 - 7200
    mvhd = box(b"mvhd", b"\0\0\0\0" + struct.pack(">IIII", created, created, 600, int(duration * 600)) + b"\0" * 80)
    tkhd = box(
        b"tkhd",
        b"\0\0\0\x07" + struct.pack(">IIIII", created, created, 1, 0, int(duration * 600)) + b"\0" * 8
        + b"\0" * 8 + struct.pack(">9i", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
        + struct.pack(">II", 1920 << 16, 1080 << 16),
    )
    loc = f"{lat:+.4f}{lon:+09.4f}/".encode()
    udta = box(b"udta", box(b"\xa9xyz", struct.pack(">HH", len(loc), 0x15C7) + loc))
    path.write_bytes(box(b"ftyp", b"qt  \0\0\0\0qt  ") + box(b"moov", mvhd + box(b"trak", tkhd) + udta))


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dev" / "library"
    rng = random.Random(42)
    spaces = {
        "shared": out / "photo",
        "demo": out / "homes" / "demo" / "Photos",
        "anna": out / "homes" / "anna" / "Photos",
    }
    n = 0
    for trip in range(22):
        name, lat, lon, landmarks = rng.choice(PLACES)
        start = datetime(2019, 1, 1) + timedelta(days=rng.randint(0, 6 * 365))
        owner = rng.choice(["shared", "shared", "demo", "demo", "anna"])
        album = f"{start.year}/{start:%m} {name}" if owner == "shared" else f"MobileBackup/iPhone/{start.year}/{start:%m}"
        folder = spaces[owner] / album
        folder.mkdir(parents=True, exist_ok=True)
        for k in range(rng.randint(4, 12)):
            dt = start + timedelta(hours=rng.randint(0, 72), minutes=rng.randint(0, 59))
            plat = lat + rng.uniform(-0.02, 0.02)
            plon = lon + rng.uniform(-0.03, 0.03)
            sign = None
            r = rng.random()
            if r < 0.35:
                sign = rng.choice(landmarks)
            elif r < 0.45:
                sign = rng.choice(SIGNS)
            im = scene(rng, sign)
            fname = f"IMG_{1000 + n:04d}.JPG"
            im.save(folder / fname, "JPEG", quality=85, exif=exif_for(dt, plat, plon, rng))
            n += 1
            if trip == 3 and k == 0:  # a Live Photo pair
                fake_mov(folder / fname.replace(".JPG", ".MOV"), dt, plat, plon, 2.8)
    # photos without GPS (screenshots, scans)
    misc = spaces["demo"] / "Screenshots"
    misc.mkdir(parents=True, exist_ok=True)
    for k, text in enumerate(["Faktura VAT 2024/03", "Bilet PKP Wrocław - Kraków", "Lista zakupów"]):
        im = Image.new("RGB", (1170, 900), "white")
        d = ImageDraw.Draw(im)
        d.text((60, 80), text, font=font(64), fill="black")
        d.text((60, 200), "Zażółć gęślą jaźń 123.45 PLN", font=font(44, bold=False), fill=(60, 60, 60))
        im.save(misc / f"Screenshot 2024-0{k + 3}-1{k} at 10.0{k}.00.png")
    vid = spaces["shared"] / "2023" / "07 Video"
    vid.mkdir(parents=True, exist_ok=True)
    fake_mov(vid / "IMG_9001.MOV", datetime(2023, 7, 20, 18, 30), 54.4416, 18.5601, 14.0)
    print(f"generated {n} photos in {out}")


if __name__ == "__main__":
    main()
