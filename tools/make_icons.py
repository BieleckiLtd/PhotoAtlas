"""Render PhotoAtlas icons (PWA, favicon, DSM package/menu icons) with Pillow.

    python tools/make_icons.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
S = 1024  # master size


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def master(maskable: bool = False) -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # diagonal gradient background
    grad = Image.new("RGB", (S, S))
    top, bottom = (38, 198, 218), (10, 92, 255)
    px = grad.load()
    for y in range(S):
        for x in range(S):
            px[x, y] = lerp(top, bottom, (x * 0.35 + y * 0.65) / S)
    mask = Image.new("L", (S, S), 0)
    if maskable:
        mask.paste(255, (0, 0, S, S))
    else:
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.225), fill=255)
    img.paste(grad, (0, 0), mask)

    scale = 0.78 if maskable else 1.0
    cx, cy = S / 2, S / 2 + 10 * scale

    def P(x, y):
        return (cx + (x - 512) * scale, cy + (y - 512) * scale)

    # soft shadow under the pin
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse((*P(380, 820), *P(644, 880)), fill=(0, 0, 40, 90))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(18)))

    d = ImageDraw.Draw(img)
    # map pin: circle + tip
    r = 230 * scale
    head = P(512, 420)
    d.ellipse((head[0] - r, head[1] - r, head[0] + r, head[1] + r), fill=(255, 255, 255, 255))
    d.polygon([P(318, 545), P(706, 545), P(512, 850)], fill=(255, 255, 255, 255))
    # photo inside the pin: rounded square with mountains + sun
    inner = 150 * scale
    box = (head[0] - inner, head[1] - inner, head[0] + inner, head[1] + inner)
    photo = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    pd = ImageDraw.Draw(photo)
    pd.rounded_rectangle(box, radius=int(46 * scale), fill=(14, 120, 245, 255))
    pd.ellipse((*P(555, 300), *P(625, 370)), fill=(255, 214, 10, 255))
    pd.polygon([P(362, 570), P(462, 420), P(540, 520), P(590, 460), P(662, 570)], fill=(255, 255, 255, 235))
    clip = Image.new("L", (S, S), 0)
    ImageDraw.Draw(clip).rounded_rectangle(box, radius=int(46 * scale), fill=255)
    img.paste(photo, (0, 0), Image.composite(photo.getchannel("A"), Image.new("L", (S, S), 0), clip))
    return img


def save(img: Image.Image, path: Path, size: int, bg=None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    out = img.resize((size, size), Image.Resampling.LANCZOS)
    if bg is not None:
        flat = Image.new("RGB", out.size, bg)
        flat.paste(out, (0, 0), out)
        out = flat
    out.save(path, optimize=True)


def main() -> None:
    m = master()
    mm = master(maskable=True)
    pub = ROOT / "frontend" / "public" / "icons"
    save(m, pub / "icon-192.png", 192)
    save(m, pub / "icon-512.png", 512)
    save(mm, pub / "maskable-512.png", 512)
    save(mm, pub / "apple-touch-icon.png", 180, bg=(10, 92, 255))
    save(m, pub / "favicon-32.png", 32)
    spk = ROOT / "spk"
    # DSM 7.0+ specifies 64x64 for PACKAGE_ICON.PNG and 256x256 for PACKAGE_ICON_256.PNG.
    save(m, spk / "PACKAGE_ICON.PNG", 64)
    save(m, spk / "PACKAGE_ICON_256.PNG", 256)
    for size in (16, 24, 32, 48, 64, 72, 256):
        save(m, spk / "package" / "ui" / "images" / f"PhotoAtlas_{size}.png", size)
    (pub / "favicon.svg").write_text(
        """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#26c6da"/><stop offset="1" stop-color="#0a5cff"/></linearGradient></defs>
<rect width="64" height="64" rx="14" fill="url(#g)"/>
<path d="M32 12a14 14 0 0 0-14 14c0 10 14 26 14 26s14-16 14-26a14 14 0 0 0-14-14z" fill="#fff"/>
<rect x="23" y="17" width="18" height="18" rx="3" fill="#0e78f5"/>
<path d="M24 33l6-8 5 6 3-3 3 5z" fill="#fff"/><circle cx="36" cy="22" r="2.2" fill="#ffd60a"/>
</svg>
""",
        encoding="utf-8",
    )
    print("icons written")


if __name__ == "__main__":
    main()
