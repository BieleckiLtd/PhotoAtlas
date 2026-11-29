"""Diacritic-insensitive text folding shared by indexing and querying.

SQLite's ``remove_diacritics`` only strips combining marks, so letters without a
Unicode decomposition (Polish ``ł``, Danish ``ø`` …) would not match their ASCII
form. We fold everything ourselves before it reaches FTS5, and fold the query
the same way, so "wroclaw" finds "Wrocław".
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime

_SPECIAL = str.maketrans(
    {
        "ł": "l", "Ł": "l", "ø": "o", "Ø": "o", "đ": "d", "Đ": "d", "ð": "d", "Ð": "d",
        "ß": "ss", "ẞ": "ss", "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "þ": "th",
        "Þ": "th", "ı": "i", "ħ": "h", "Ħ": "h", "ŀ": "l", "Ŀ": "l", "ŧ": "t", "Ŧ": "t",
    }
)
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def fold(text: str | None) -> str:
    if not text:
        return ""
    text = text.translate(_SPECIAL)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.lower()


def tokens(text: str | None) -> list[str]:
    return _TOKEN_RE.findall(fold(text))


def ocr_l_variants(phrase: str, max_positions: int = 3) -> list[str]:
    """Spellings of ``phrase`` with some ``l`` replaced by ``t``.

    The PP-OCR Latin models very often read Polish "ł" as "t" ("Wrocław" ->
    "Wroctaw"), so OCR text is also matched with these variants.
    """
    idx = [i for i, c in enumerate(phrase) if c == "l"]
    if not idx:
        return []
    if len(idx) > max_positions:
        combos = [idx] + [[i] for i in idx]
    else:
        combos = [[idx[j] for j in range(len(idx)) if mask >> j & 1] for mask in range(1, 1 << len(idx))]
    out = []
    for combo in combos:
        chars = list(phrase)
        for i in combo:
            chars[i] = "t"
        out.append("".join(chars))
    return out


def build_match_query(query: str) -> str | None:
    """Turn free user input into a safe FTS5 MATCH expression.

    Every whitespace-separated term must match (AND); the last token of each
    term is a prefix ("wroc" finds "Wrocław"). Terms with inner punctuation such
    as ``2023-07`` or ``IMG_1234`` become phrases. All FTS syntax is neutralised
    because only ``[^\\W_]`` characters survive tokenisation. Terms containing
    "l" additionally match OCR text with the common ł→t misreading.
    """
    parts = []
    for term in query.split():
        toks = tokens(term)
        if not toks:
            continue
        phrase = " ".join(toks)
        variants = ocr_l_variants(phrase)
        if variants:
            alts = " OR ".join(f'ocr : "{v}"*' for v in variants)
            parts.append(f'("{phrase}"* OR {alts})')
        else:
            parts.append(f'"{phrase}"*')
    return " AND ".join(parts) if parts else None


MONTHS_EN = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
]
# Polish month names, nominative and genitive ("lipiec" / "15 lipca").
MONTHS_PL = [
    ("styczen", "stycznia"), ("luty", "lutego"), ("marzec", "marca"), ("kwiecien", "kwietnia"),
    ("maj", "maja"), ("czerwiec", "czerwca"), ("lipiec", "lipca"), ("sierpien", "sierpnia"),
    ("wrzesien", "wrzesnia"), ("pazdziernik", "pazdziernika"), ("listopad", "listopada"),
    ("grudzien", "grudnia"),
]


def date_search_text(taken_at: str | None) -> str:
    """Searchable tokens for a local ISO timestamp: year, year-month, day, month names."""
    if not taken_at:
        return ""
    try:
        dt = datetime.fromisoformat(taken_at)
    except ValueError:
        return ""
    m = dt.month - 1
    return " ".join(
        [
            f"{dt.year}",
            f"{dt.year}-{dt.month:02d}",
            f"{dt.year}-{dt.month:02d}-{dt.day:02d}",
            MONTHS_EN[m],
            MONTHS_EN[m][:3],
            *MONTHS_PL[m],
        ]
    )
