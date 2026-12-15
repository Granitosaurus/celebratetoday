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

import json
from pathlib import Path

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
