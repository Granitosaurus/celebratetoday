"""URL slugs derived from names: 'International Chess Day' -> 'international-chess-day'."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
import uuid

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_LEN = 80


def slugify(name: str, year: int | None = None) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    text = text[:MAX_LEN].rstrip("-") or "day"
    if year:
        text = f"{text}-{year}"
    return text


def private_slug() -> str:
    """Opaque slug for private entries: no name leakage via the URL."""
    return uuid.uuid4().hex[:12]


def unique_slug(conn: sqlite3.Connection, table: str, base: str) -> str:
    """`base`, or `base-2`, `base-3`, ... until it is free in `table`."""
    if table not in {"events"}:  # never interpolate arbitrary names into SQL
        raise ValueError(table)
    candidate = base
    n = 1
    while conn.execute(f"SELECT 1 FROM {table} WHERE slug = ?", (candidate,)).fetchone():
        n += 1
        candidate = f"{base}-{n}"
    return candidate
