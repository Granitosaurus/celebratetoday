"""URLs and cache headers for the files under /static.

`url` puts a hash of the file's content in its URL (`?v=`), so browsers and Cloudflare may keep
it for a year: a changed file is a new URL and nothing ever needs purging. A request without the
current hash (fonts and paper named in app.css, an old page's link) is kept for a day only.
See "Caching" in NOTES.md.
"""

from __future__ import annotations

import hashlib
import time
from functools import lru_cache
from pathlib import Path

STATIC = Path(__file__).parent / "static"
VERSIONED = "public, max-age=31536000, immutable"
UNVERSIONED = "public, max-age=86400"


@lru_cache(maxsize=16384)  # there are about 3,000 printed images, in two sizes
def _digest(path: Path, mtime_ns: int, size: int) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:10]


RECHECK_SECONDS = 5  # a page can show thousands of images: don't ask the disk for each
_checked: dict[Path, tuple[float, str]] = {}


def digest(path: Path) -> str | None:
    """A short hash of the file's content, or None without a file. Read once per change, which
    is noticed within `RECHECK_SECONDS`."""
    now = time.monotonic()
    hit = _checked.get(path)
    if hit and now - hit[0] < RECHECK_SECONDS:
        return hit[1]
    try:
        stat = path.stat()
        found = _digest(path, stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None
    _checked[path] = (now, found)
    return found


def url(name: str, file: Path | None = None) -> str:
    """The versioned URL of `static/<name>`. `file` is where it is, if not there."""
    version = digest(file or STATIC / name)
    return f"/static/{name}" + (f"?v={version}" if version else "")


def cache_control(name: str, version: str | None) -> str:
    """For a response with the file `static/<name>`, asked for with `?v=<version>`. The year is
    only for the current hash, or a stale link would pin today's content to another version."""
    return VERSIONED if version and version == digest(STATIC / name) else UNVERSIONED
