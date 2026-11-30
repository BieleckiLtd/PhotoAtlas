"""Query building for listings, search and the map (always scoped to the user's spaces)."""

from __future__ import annotations

import calendar
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from .spaces import Space
from .textnorm import build_match_query

_DATE_RE = re.compile(r"^(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?$")
FTS_WEIGHTS = "1.0, 2.0, 1.5, 0.7"  # ocr, place, path, date


@dataclass
class Filters:
    q: str | None = None
    space: str | None = None  # None/"all" | "personal" | "shared" | <space id>
    date_from: str | None = None
    date_to: str | None = None
    kind: str | None = None  # "image" | "video"
    geo: str | None = None  # "with" | "without"
    bbox: tuple[float, float, float, float] | None = None  # west, south, east, north


def date_bound(value: str | None, end: bool) -> int | None:
    """'2023', '2023-07' or '2023-07-15' -> wall-clock seconds (inclusive bounds)."""
    if not value:
        return None
    m = _DATE_RE.match(value.strip())
    if not m:
        raise ValueError(f"Invalid date: {value!r}")
    y = int(m.group(1))
    mo = int(m.group(2)) if m.group(2) else (12 if end else 1)
    if m.group(3):
        d = int(m.group(3))
    else:
        d = calendar.monthrange(y, mo)[1] if end else 1
    dt = datetime(y, mo, d, 23, 59, 59) if end else datetime(y, mo, d)
    return int(dt.replace(tzinfo=timezone.utc).timestamp())


def parse_bbox(value: str | None) -> tuple[float, float, float, float] | None:
    if not value:
        return None
    parts = [float(x) for x in value.split(",")]
    if len(parts) != 4:
        raise ValueError("bbox must be west,south,east,north")
    return parts[0], parts[1], parts[2], parts[3]


def select_spaces(visible: list[Space], which: str | None) -> list[str]:
    if not which or which == "all":
        return [s.id for s in visible]
    if which == "personal":
        return [s.id for s in visible if s.kind == "personal"]
    if which == "shared":
        return [s.id for s in visible if s.kind == "shared"]
    return [s.id for s in visible if s.id == which]


@dataclass
class Query:
    from_sql: str
    where_sql: str
    params: list  # parameters of from_sql, then of where_sql
    has_fts: bool
    mode: str = "plain"  # "plain" | "fts" (keyword match) | "hybrid" (keyword or visual match)


def build_query(f: Filters, visible: list[Space], semantic: list[int] | None = None) -> Query:
    """semantic: ids of visually matching photos (best first) to include besides keyword matches."""
    space_ids = select_spaces(visible, f.space)
    where = ["p.hidden = 0"]
    from_params: list = []
    params: list = []
    if space_ids:
        where.append(f"p.space IN ({','.join('?' * len(space_ids))})")
        params += space_ids
    else:
        where.append("0")
    from_sql = "photos p"
    has_fts = False
    mode = "plain"
    match = build_match_query(f.q) if f.q else None
    if match and semantic:
        # Keyword hits ranked by bm25 (rn), visual hits by similarity (pos); a photo can be either
        # or both. Starting from the matches (not from every photo) keeps this fast on a NAS.
        from_sql = (
            "(SELECT id, MIN(pos) AS pos, MIN(rn) AS rn FROM ("
            "SELECT CAST(value AS INTEGER) AS id, CAST(key AS INTEGER) AS pos, NULL AS rn FROM json_each(?) "
            "UNION ALL SELECT id, NULL, ROW_NUMBER() OVER (ORDER BY r) FROM "
            f"(SELECT rowid AS id, bm25(photos_fts, {FTS_WEIGHTS}) AS r FROM photos_fts WHERE photos_fts MATCH ?)"
            ") GROUP BY id) m JOIN photos p ON p.id = m.id"
        )
        from_params += [json.dumps(semantic), match]
        mode = "hybrid"
    elif match:
        from_sql = "photos_fts JOIN photos p ON p.id = photos_fts.rowid"
        where.append("photos_fts MATCH ?")
        params.append(match)
        has_fts = True
        mode = "fts"
    lo, hi = date_bound(f.date_from, False), date_bound(f.date_to, True)
    if lo is not None:
        where.append("p.taken_ts >= ?")
        params.append(lo)
    if hi is not None:
        where.append("p.taken_ts <= ?")
        params.append(hi)
    if f.kind in ("image", "video"):
        where.append("p.kind = ?")
        params.append(f.kind)
    if f.geo == "with":
        where.append("p.lat IS NOT NULL")
    elif f.geo == "without":
        where.append("p.lat IS NULL")
    if f.bbox:
        w, s, e, n = f.bbox
        where.append("p.lat BETWEEN ? AND ?")
        params += [s, n]
        if e - w < 360:
            # Leaflet can report longitudes beyond ±180 after panning around the globe.
            def norm(x: float) -> float:
                return x if -180 <= x <= 180 else ((x + 180) % 360) - 180

            w, e = norm(w), norm(e)
            if w <= e:
                where.append("p.lon BETWEEN ? AND ?")
                params += [w, e]
            else:  # crosses the antimeridian
                where.append("(p.lon >= ? OR p.lon <= ?)")
                params += [w, e]
    return Query(from_sql, " AND ".join(where), from_params + params, has_fts, mode)


def order_sql(sort: str, q: Query | bool) -> str:
    mode = q.mode if isinstance(q, Query) else ("fts" if q else "plain")
    if sort == "relevance" and mode == "hybrid":
        # Reciprocal rank fusion: a photo that matches both ways comes first.
        return "(COALESCE(1.0 / (60 + m.rn), 0) + COALESCE(1.0 / (61 + m.pos), 0)) DESC, p.taken_ts DESC"
    if sort == "relevance" and mode == "fts":
        return f"bm25(photos_fts, {FTS_WEIGHTS}), p.taken_ts DESC"
    if sort == "date_asc":
        return "p.taken_ts ASC, p.id ASC"
    return "p.taken_ts DESC, p.id DESC"
