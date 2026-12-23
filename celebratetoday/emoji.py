"""Emoji the Pebble can draw, and how to normalise what people paste.

PebbleOS (v4.33.0+) ships emoji fonts with 1,393 single-codepoint glyphs. The
allow-list in `emoji_allowlist.json` is generated from the firmware's own
emoji test app by `scripts/gen_emoji.py`. Anything else renders as a box on
the watch, so the site only stores codepoints from that list.

The firmware also strips variation selectors, zero-width joiners and skin-tone
modifiers before lookup, and draws every flag as one generic flag. We do the
same reduction here and store the single base character.
"""

from __future__ import annotations

import functools
import json
from pathlib import Path

from markupsafe import Markup

from . import assets

HERE = Path(__file__).parent
_RANGES: list[tuple[int, int]] = [
    (int(a, 16), int(b, 16)) for a, b in json.loads((HERE / "emoji_allowlist.json").read_text())
]
FLAG_RANGE = (0x1F1E6, 0x1F1FF)  # regional indicators; pairs make flags
IGNORED = {0xFE0E, 0xFE0F, 0x200D, 0x20E3}  # VS15, VS16, ZWJ, keycap
SKIN_TONES = (0x1F3FB, 0x1F3FF)
MAX_INPUT = 32  # characters; a pasted ZWJ family sequence is ~10


def is_allowed(codepoint: int) -> bool:
    for lo, hi in _RANGES:
        if lo <= codepoint <= hi:
            return True
    return False


def normalize(text: str | None) -> str | None:
    """First drawable base emoji in `text`, or None when there is nothing usable.

    'thumbs up with skin tone' -> plain thumbs up; 'woman technologist' (ZWJ
    sequence) -> the leading person glyph; a country flag -> None, because the
    watch can't tell flags apart and would show a generic one.
    """
    if not text:
        return None
    for ch in text.strip()[:MAX_INPUT]:
        cp = ord(ch)
        if cp in IGNORED or SKIN_TONES[0] <= cp <= SKIN_TONES[1] or ch.isspace():
            continue
        if FLAG_RANGE[0] <= cp <= FLAG_RANGE[1]:
            return None
        return ch if is_allowed(cp) else None
    return None


def hexcode(char: str) -> str:
    return f"{ord(char):04X}"


def count() -> int:
    return sum(hi - lo + 1 for lo, hi in _RANGES)


# ---------------------------------------------------------------- printed images
# `scripts/press_emoji.py` prints every allowed emoji into static/emoji/<kind>/<HEX>.webp at
# build time: `press` is the newsprint halftone for photos, `flat` the plain glyph for small
# places. Pages use these instead of the visitor's emoji font, so they look the same everywhere.

PRINTED_DIR = HERE / "static" / "emoji"
PRINTED_SIZE = {"press": 480, "flat": 72}


@functools.cache
def _printed(kind: str) -> frozenset[str]:
    folder = PRINTED_DIR / kind
    return frozenset(p.stem for p in folder.glob("*.webp")) if folder.is_dir() else frozenset()


def image_name(char: str | None, kind: str = "press") -> str | None:
    """The printed image of an emoji as a path under static/, or None if there isn't one."""
    base = normalize(char)
    if not base or kind not in PRINTED_SIZE or hexcode(base) not in _printed(kind):
        return None
    return f"emoji/{kind}/{hexcode(base)}.webp"


def image_url(char: str | None, kind: str = "press") -> str | None:
    """URL of the printed image for an emoji, or None if there isn't one (the page then falls
    back to the character itself)."""
    name = image_name(char, kind)
    return assets.url(name, PRINTED_DIR / name.removeprefix("emoji/")) if name else None


def img(char: str | None, kind: str = "press", cls: str = "", alt: str = "") -> Markup:
    """An emoji as its printed image, or as text when nothing was printed for it. Decorative
    unless `alt` is given."""
    url = image_url(char, kind)
    if url is None:
        if alt:
            return Markup(
                '<span class="emoji-glyph {}" role="img" aria-label="{}">{}</span>'
            ).format(cls, alt, char or "·")
        return Markup('<span class="emoji-glyph {}" aria-hidden="true">{}</span>').format(
            cls, char or "·"
        )
    size = PRINTED_SIZE[kind]
    return Markup(
        '<img class="emoji-{} {}" src="{}" alt="{}" width="{}" height="{}" loading="lazy"'
        ' decoding="async" />'
    ).format(kind, cls, url, alt, size, size)
