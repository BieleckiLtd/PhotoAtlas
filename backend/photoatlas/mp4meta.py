"""Minimal ISO-BMFF / QuickTime reader for MOV, MP4, M4V, 3GP.

Reads only box headers and the few small boxes we need (seeking past ``mdat``),
so even multi-GB videos are cheap: creation time, duration, dimensions and GPS
location (``©xyz`` or Apple's ``com.apple.quicktime.location.ISO6709`` key).
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import BinaryIO, Iterator

MAC_EPOCH_OFFSET = 2082844800  # seconds between 1904-01-01 and 1970-01-01
_ISO6709 = re.compile(r"([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)?")


@dataclass
class VideoMeta:
    created_utc: datetime | None = None   # from mvhd (UTC)
    created_local: datetime | None = None  # from Apple creationdate (wall clock)
    tz_offset: str | None = None
    duration: float | None = None
    width: int | None = None
    height: int | None = None
    lat: float | None = None
    lon: float | None = None
    alt: float | None = None
    make: str | None = None
    model: str | None = None


def _boxes(f: BinaryIO, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        hdr = f.read(8)
        if len(hdr) < 8:
            return
        size, typ = struct.unpack(">I4s", hdr)
        hlen = 8
        if size == 1:
            ext = f.read(8)
            if len(ext) < 8:
                return
            size = struct.unpack(">Q", ext)[0]
            hlen = 16
        elif size == 0:
            size = end - pos
        if size < hlen or pos + size > end + 8:  # tolerate tiny overruns at EOF
            return
        yield typ, pos + hlen, min(pos + size, end)
        pos += size


def _read(f: BinaryIO, start: int, end: int, limit: int = 1 << 20) -> bytes:
    f.seek(start)
    return f.read(min(end - start, limit))


def parse_iso6709(s: str) -> tuple[float, float, float | None] | None:
    m = _ISO6709.match(s.strip())
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    alt = float(m.group(3)) if m.group(3) else None
    return lat, lon, alt


def _parse_apple_date(s: str) -> tuple[datetime, str | None] | None:
    s = s.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(s, fmt)
        except ValueError:
            continue
        off = None
        if dt.utcoffset() is not None:
            total = int(dt.utcoffset().total_seconds() // 60)
            sign = "+" if total >= 0 else "-"
            off = f"{sign}{abs(total) // 60:02d}:{abs(total) % 60:02d}"
        return dt.replace(tzinfo=None), off
    return None


def _parse_mvhd(data: bytes, meta: VideoMeta) -> None:
    if len(data) < 20:
        return
    version = data[0]
    if version == 1 and len(data) >= 32:
        created, _mod, timescale, duration = struct.unpack(">QQIQ", data[4:32])
    else:
        created, _mod, timescale, duration = struct.unpack(">IIII", data[4:20])
    if created > MAC_EPOCH_OFFSET:
        try:
            meta.created_utc = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(
                seconds=created - MAC_EPOCH_OFFSET
            )
        except OverflowError:
            pass
    if timescale:
        meta.duration = round(duration / timescale, 3)


def _parse_tkhd(data: bytes, meta: VideoMeta) -> None:
    version = data[0] if data else 0
    off = 88 if version == 1 else 76  # start of width/height fixed-point fields
    if len(data) < off + 8:
        return
    matrix_off = off - 36
    a, b, _u, c, d = struct.unpack(">iiiii", data[matrix_off : matrix_off + 20])
    w, h = struct.unpack(">II", data[off : off + 8])
    w, h = w >> 16, h >> 16
    if w and h and (meta.width is None or w * h > meta.width * meta.height):
        if a == 0 and d == 0 and abs(b) == 0x10000 and abs(c) == 0x10000:
            w, h = h, w  # rotated 90/270 degrees (portrait phone video)
        meta.width, meta.height = w, h


def _parse_meta(f: BinaryIO, start: int, end: int, meta: VideoMeta) -> None:
    # QuickTime 'meta' has no version/flags; ISO 'meta' (full box) has 4 bytes.
    f.seek(start)
    probe = f.read(8)
    if len(probe) == 8 and probe[4:8] not in (b"hdlr", b"keys", b"ilst"):
        start += 4
    keys: list[str] = []
    ilst: tuple[int, int] | None = None
    for typ, s, e in _boxes(f, start, end):
        if typ == b"keys":
            data = _read(f, s, e)
            if len(data) < 8:
                continue
            count = struct.unpack(">I", data[4:8])[0]
            p = 8
            for _ in range(count):
                if p + 8 > len(data):
                    break
                ksize = struct.unpack(">I", data[p : p + 4])[0]
                if ksize < 8:
                    break
                keys.append(data[p + 8 : p + ksize].decode("utf-8", "replace"))
                p += ksize
        elif typ == b"ilst":
            ilst = (s, e)
    if ilst is None:
        return
    for typ, s, e in _boxes(f, *ilst):
        idx = struct.unpack(">I", typ)[0]
        name = keys[idx - 1] if keys and 1 <= idx <= len(keys) else typ.decode("latin-1")
        value = None
        for dtyp, ds, de in _boxes(f, s, e):
            if dtyp == b"data":
                raw = _read(f, ds, de, 4096)
                if len(raw) >= 8 and struct.unpack(">I", raw[0:4])[0] in (1, 0):
                    value = raw[8:].decode("utf-8", "replace")
                break
        if not value:
            continue
        if name in ("com.apple.quicktime.location.ISO6709", "\xa9xyz") and meta.lat is None:
            loc = parse_iso6709(value)
            if loc:
                meta.lat, meta.lon, meta.alt = loc
        elif name == "com.apple.quicktime.creationdate":
            parsed = _parse_apple_date(value)
            if parsed:
                meta.created_local, meta.tz_offset = parsed
        elif name == "com.apple.quicktime.make":
            meta.make = value.strip()
        elif name == "com.apple.quicktime.model":
            meta.model = value.strip()


def _parse_udta(f: BinaryIO, start: int, end: int, meta: VideoMeta) -> None:
    for typ, s, e in _boxes(f, start, end):
        if typ == b"\xa9xyz" and meta.lat is None:
            data = _read(f, s, e, 512)
            if len(data) > 4:
                loc = parse_iso6709(data[4:].decode("utf-8", "replace"))
                if loc:
                    meta.lat, meta.lon, meta.alt = loc
        elif typ == b"meta":
            _parse_meta(f, s, e, meta)


def read_video_meta(f: BinaryIO) -> VideoMeta:
    meta = VideoMeta()
    f.seek(0, 2)
    size = f.tell()
    for typ, s, e in _boxes(f, 0, size):
        if typ != b"moov":
            continue
        for ctyp, cs, ce in _boxes(f, s, e):
            if ctyp == b"mvhd":
                _parse_mvhd(_read(f, cs, ce, 256), meta)
            elif ctyp == b"trak":
                for ttyp, ts, te in _boxes(f, cs, ce):
                    if ttyp == b"tkhd":
                        _parse_tkhd(_read(f, ts, te, 256), meta)
            elif ctyp == b"udta":
                _parse_udta(f, cs, ce, meta)
            elif ctyp == b"meta":
                _parse_meta(f, cs, ce, meta)
        break
    return meta
