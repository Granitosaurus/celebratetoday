"""Drawn pictures for events whose key emoji is a poor likeness (a canary shown as 🐦).

`event_art.json` maps "mm-dd/slug" to the drawing's name and the emoji it stands in for; it is
written by `scripts/publish_art.py` from `seed/art/<calendar>/<slug>.svg`. The printed images
are built from the same SVGs into static/art/<kind>/<calendar>/<slug>.webp by
`scripts/press_art.py`, in the same two kinds as the emoji (see `emoji.PRINTED_SIZE`).

Only the web pages use these. Exports, the API and the watch keep the emoji.
"""

from __future__ import annotations

import functools
import json
import re
from pathlib import Path

from markupsafe import Markup

from . import assets, dates, emoji

HERE = Path(__file__).parent
MANIFEST = HERE / "event_art.json"
PRINTED_DIR = HERE / "static" / "art"


@functools.cache
def _manifest() -> dict[str, list[str]]:
    return json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}


@functools.cache
def _printed(kind: str) -> frozenset[str]:
    folder = PRINTED_DIR / kind
    return frozenset(
        p.relative_to(folder).with_suffix("").as_posix() for p in folder.glob("*/*.webp")
    )


def find(event: dict, kind: str = "press") -> str | None:
    """The name of the drawing to show for an event, or None to show its emoji. Site events
    only, and only while the emoji the page would show is the one the drawing stands in for: a
    calendar's own pick of emoji wins."""
    if event.get("owner_id") is not None or not event.get("slug"):
        return None
    day = dates.key(event["month"], event["day"])
    slug = event["slug"]
    # slugs.unique_slug adds -2, -3 when another event already has the name
    entry = _manifest().get(f"{day}/{slug}") or _manifest().get(
        f"{day}/{re.sub(r'-[0-9]+$', '', slug)}"
    )
    if not entry:
        return None
    name, stands_for = entry
    shown = event.get("shown_emoji") or event.get("emoji")
    if emoji.normalize(shown) != stands_for or name not in _printed(kind):
        return None
    return name


def img(event: dict, kind: str = "press", cls: str = "", alt: str = "") -> Markup:
    """An event's picture: its drawing if it has one, else its key emoji. Decorative unless
    `alt` (the emoji's text) is given; a drawing is then described by the event's name."""
    name = find(event, kind)
    if name is None:
        return emoji.img(event.get("shown_emoji") or event.get("emoji"), kind, cls, alt)
    size = emoji.PRINTED_SIZE[kind]
    file = f"{kind}/{name}.webp"
    src = assets.url(f"art/{file}", PRINTED_DIR / file)
    return Markup(
        '<img class="emoji-{} {}" src="{}" alt="{}" width="{}" height="{}"'
        ' loading="lazy" decoding="async" />'
    ).format(kind, cls, src, event["name"] if alt else "", size, size)
