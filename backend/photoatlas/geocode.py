"""Offline reverse geocoding from a compact GeoNames-derived SQLite file.

``build_geonames_db`` turns GeoNames' ``cities1000.txt`` + ``admin1CodesASCII.txt``
+ ``countryInfo.txt`` into ``geonames.sqlite`` (done at package build time by
``tools/fetch_geonames.py``). Lookups use a 0.5° grid index, so each query only
looks at a few hundred candidate places.
"""

from __future__ import annotations

import logging
import math
import sqlite3
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

GEOCODER_VERSION = 2
CELL = 0.5
SKIP_FCODES = {"PPLH", "PPLQ", "PPLW", "PPLCH", "PPLR"}
MAX_LOCALITY_KM = 30.0
MAX_ALT_CHARS = 700

# Polish country names (searchable alongside the English GeoNames names).
COUNTRY_PL = {
    "PL": "Polska", "DE": "Niemcy", "CZ": "Czechy", "SK": "Słowacja", "UA": "Ukraina",
    "BY": "Białoruś", "LT": "Litwa", "LV": "Łotwa", "EE": "Estonia", "RU": "Rosja",
    "AT": "Austria", "CH": "Szwajcaria", "HU": "Węgry", "RO": "Rumunia", "BG": "Bułgaria",
    "HR": "Chorwacja", "SI": "Słowenia", "RS": "Serbia", "BA": "Bośnia i Hercegowina",
    "ME": "Czarnogóra", "MK": "Macedonia Północna", "AL": "Albania", "GR": "Grecja",
    "IT": "Włochy", "ES": "Hiszpania", "PT": "Portugalia", "FR": "Francja", "BE": "Belgia",
    "NL": "Holandia Niderlandy", "LU": "Luksemburg", "GB": "Wielka Brytania Anglia",
    "IE": "Irlandia", "IS": "Islandia", "NO": "Norwegia", "SE": "Szwecja", "FI": "Finlandia",
    "DK": "Dania", "MT": "Malta", "CY": "Cypr", "TR": "Turcja", "MD": "Mołdawia",
    "GE": "Gruzja", "AM": "Armenia", "AZ": "Azerbejdżan", "IL": "Izrael", "EG": "Egipt",
    "MA": "Maroko", "TN": "Tunezja", "AE": "Zjednoczone Emiraty Arabskie", "JO": "Jordania",
    "US": "Stany Zjednoczone USA", "CA": "Kanada", "MX": "Meksyk", "CU": "Kuba",
    "DO": "Dominikana", "BR": "Brazylia", "AR": "Argentyna", "CL": "Chile", "PE": "Peru",
    "JP": "Japonia", "CN": "Chiny", "KR": "Korea Południowa", "IN": "Indie", "TH": "Tajlandia",
    "VN": "Wietnam", "ID": "Indonezja", "MY": "Malezja", "SG": "Singapur", "PH": "Filipiny",
    "LK": "Sri Lanka", "MV": "Malediwy", "AU": "Australia", "NZ": "Nowa Zelandia",
    "ZA": "Republika Południowej Afryki RPA", "KE": "Kenia", "TZ": "Tanzania",
    "VA": "Watykan", "MC": "Monako", "SM": "San Marino", "AD": "Andora", "LI": "Liechtenstein",
}


@dataclass
class Place:
    name: str | None
    city: str | None
    admin1: str | None
    country: str | None
    cc: str | None
    names: str  # extra searchable names

    def label(self) -> str:
        parts = []
        for x in (self.name, self.city, self.country):
            if x and x not in parts:
                parts.append(x)
        return ", ".join(parts)


def _cell(lat: float, lon: float) -> int:
    return (math.floor(lat / CELL) + 360) * 10000 + (math.floor(lon / CELL) + 720)


def _haversine_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 12742.0 * math.asin(min(1.0, math.sqrt(a)))


def _is_latin(name: str) -> bool:
    has_alpha = False
    for ch in name:
        if ch.isalpha():
            has_alpha = True
            try:
                if not unicodedata.name(ch).startswith("LATIN"):
                    return False
            except ValueError:
                return False
    return has_alpha


def _alt_names(name: str, ascii_name: str, alternates: str) -> str:
    seen = {name.lower(), ascii_name.lower()}
    out: list[str] = []
    total = 0
    for alt in alternates.split(","):
        alt = alt.strip()
        if len(alt) < 3 or alt.lower() in seen or not _is_latin(alt):
            continue
        if alt.isupper() and len(alt) <= 4:  # airport/abbreviation codes
            continue
        seen.add(alt.lower())
        if total + len(alt) > MAX_ALT_CHARS:
            break
        out.append(alt)
        total += len(alt) + 1
    if ascii_name and ascii_name.lower() != name.lower():
        out.insert(0, ascii_name)
    return " ".join(out)


def build_geonames_db(cities: Path, admin1: Path, countries: Path, out: Path) -> int:
    admin1_names: dict[str, str] = {}
    with open(admin1, encoding="utf-8") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 2:
                admin1_names[parts[0]] = parts[1]
    country_names: dict[str, str] = {}
    with open(countries, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) > 4:
                country_names[parts[0]] = parts[4]

    tmp = out.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    conn = sqlite3.connect(tmp)
    conn.executescript(
        """
        CREATE TABLE places (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL,
            cell INTEGER NOT NULL, fcode TEXT, cc TEXT, admin1 TEXT, pop INTEGER, alt TEXT
        );
        CREATE TABLE countries (cc TEXT PRIMARY KEY, name TEXT, name_pl TEXT);
        CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT);
        """
    )
    n = 0
    with open(cities, encoding="utf-8") as fh:
        batch = []
        for line in fh:
            f = line.rstrip("\n").split("\t")
            if len(f) < 15 or f[6] != "P" or f[7] in SKIP_FCODES:
                continue
            lat, lon = float(f[4]), float(f[5])
            cc = f[8]
            batch.append(
                (
                    int(f[0]), f[1], lat, lon, _cell(lat, lon), f[7], cc,
                    admin1_names.get(f"{cc}.{f[10]}"), int(f[14] or 0), _alt_names(f[1], f[2], f[3]),
                )
            )
            if len(batch) >= 5000:
                conn.executemany("INSERT INTO places VALUES (?,?,?,?,?,?,?,?,?,?)", batch)
                n += len(batch)
                batch = []
        conn.executemany("INSERT INTO places VALUES (?,?,?,?,?,?,?,?,?,?)", batch)
        n += len(batch)
    conn.executemany(
        "INSERT INTO countries VALUES (?,?,?)",
        [(cc, name, COUNTRY_PL.get(cc)) for cc, name in country_names.items()],
    )
    conn.execute("CREATE INDEX places_cell ON places (cell)")
    conn.execute("INSERT INTO info VALUES ('version', ?)", (str(GEOCODER_VERSION),))
    conn.commit()
    conn.execute("VACUUM")
    conn.close()
    out.unlink(missing_ok=True)
    tmp.rename(out)
    return n


class Geocoder:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self.conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
        self.countries = {
            cc: (name, name_pl) for cc, name, name_pl in self.conn.execute("SELECT cc, name, name_pl FROM countries")
        }

    def _candidates(self, lat: float, lon: float, radius_cells: int):
        base_r = math.floor(lat / CELL) + 360
        base_c = math.floor(lon / CELL) + 720
        cells = [
            (base_r + dr) * 10000 + (base_c + dc)
            for dr in range(-radius_cells, radius_cells + 1)
            for dc in range(-radius_cells, radius_cells + 1)
        ]
        q = f"SELECT name, lat, lon, fcode, cc, admin1, pop, alt FROM places WHERE cell IN ({','.join('?' * len(cells))})"
        with self._lock:
            return self.conn.execute(q, cells).fetchall()

    def lookup(self, lat: float, lon: float) -> Place | None:
        rows = self._candidates(lat, lon, 1)
        if not rows:
            rows = self._candidates(lat, lon, 2)
        if not rows:
            return None
        scored = sorted(((_haversine_km(lat, lon, r[1], r[2]), r) for r in rows), key=lambda x: x[0])
        dist, near = scored[0]
        if dist > MAX_LOCALITY_KM * 2:
            return None
        # Bigger nearby city for context (e.g. district "Krzyki" -> city "Wrocław").
        city = None
        for d, r in scored:
            if r[3] == "PPLX":  # a district is never the "city" of another district
                continue
            pop = r[6] or 0
            limit = 35.0 if pop >= 500_000 else 20.0 if pop >= 50_000 else 0.0
            if d <= limit and pop > (near[6] or 0):
                city = r
                break
        cc = near[4]
        country, country_pl = self.countries.get(cc, (None, None))
        locality = near if dist <= MAX_LOCALITY_KM else None
        names = " ".join(
            x for x in (locality[7] if locality else None, city[7] if city else None, country_pl) if x
        )
        return Place(
            name=locality[0] if locality else None,
            city=city[0] if city and (not locality or city[0] != locality[0]) else None,
            admin1=near[5],
            country=country,
            cc=cc,
            names=names,
        )
