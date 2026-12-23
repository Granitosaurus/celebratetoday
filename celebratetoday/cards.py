"""Share cards: the 1200×630 picture social sites and chat apps show for a link (og:image).

A card is a clipping from the gazette: the masthead, then a halftone picture (or four) beside a
kicker, a headline and some text. `for_event`, `for_day`, `for_month`, `for_calendar` and `site`
say what goes on a card; `render` draws it with Pillow from the site's own fonts, paper and
printed pictures. `routes/cards.py` serves them, `web.render` puts their URLs in the pages.

The fonts only hold Latin letters. Text with any other letters (Thai, Cyrillic) can't be drawn,
so the route falls back to the untranslated text, then to the site's card: see `best`.
Interface words come from strings the templates already use, so they need no catalog entries.
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
import threading
import unicodedata
from collections.abc import Iterable
from dataclasses import astuple, dataclass
from functools import cache, lru_cache
from pathlib import Path
from urllib.parse import quote

from babel.numbers import format_decimal
from PIL import Image, ImageChops, ImageDraw, ImageFont

from . import art, dates, emoji, i18n, ui
from .config import SITE_NAME, SOURCE_LANG, settings

log = logging.getLogger("celebratetoday")

STATIC = Path(__file__).parent / "static"
WIDTH, HEIGHT = 1200, 630
DESIGN = 1  # bump when the drawing changes, so cards get new URLs

PAPER = "#f0ede6"
INK = "#1f1b18"
INK_SOFT = "#4a443e"
BLUE = "#3f6f8f"
MARKER = "#f2d77a"

MOTTO = "Something worth celebrating, every day of the year"
SITE_EMOJI = ("🎉", "🌍", "🎂", "🌙")


@dataclass(frozen=True, slots=True)
class Card:
    title: str
    kicker: str = ""
    text: str = ""  # a paragraph ...
    lines: tuple[str, ...] = ()  # ... or a list, one entry per line
    pictures: tuple[str, ...] = ()  # printed images, relative to static/

    @property
    def version(self) -> str:
        """Changes whenever the picture would, for `?v=` in its URL."""
        return hashlib.sha256(repr((DESIGN, astuple(self))).encode()).hexdigest()[:10]


# ------------------------------------------------------------------ what goes on a card


def _pictures(rows: Iterable[dict]) -> tuple[str, ...]:
    """The printed pictures of up to four events, without repeats: four or one, since two or
    three don't fill the square."""
    found: list[str] = []
    for e in rows:
        path = _event_picture(e)
        if path and path not in found:
            found.append(path)
        if len(found) == 4:
            return tuple(found)
    return tuple(found[:1])


def _event_picture(e: dict) -> str | None:
    name = art.find(e)
    return f"art/press/{name}.webp" if name else _emoji_picture(e.get("shown_emoji") or e["emoji"])


def _emoji_picture(char: str | None) -> str | None:
    url = emoji.image_url(char)
    return url.removeprefix("/static/") if url else None


def site() -> Card:
    """Any page without a card of its own."""
    found = [p for p in map(_emoji_picture, SITE_EMOJI) if p]
    return Card(title=MOTTO, pictures=tuple(found) if len(found) == 4 else tuple(found[:1]))


def for_event(e: dict, lang: str = SOURCE_LANG) -> Card:
    return Card(
        title=e["name"],
        kicker=dates.label(e["month"], e["day"], ui.page_lang(lang)),
        text=e["description"] or "",
        pictures=_pictures([e]),
    )


def for_day(month: int, day: int, stories: list[dict], lang: str = SOURCE_LANG) -> Card:
    lang = ui.page_lang(lang)
    return Card(
        title=dates.label(month, day, lang),
        kicker=ui.tr(lang, "special days"),
        lines=tuple(e["name"] for e in stories[:4]),
        pictures=_pictures(stories),
    )


def for_month(month: int, by_day: dict[int, list[dict]], lang: str = SOURCE_LANG) -> Card:
    """`by_day` is each day's events, like the month page's; the card takes the first of each."""
    lang = ui.page_lang(lang)
    firsts = [by_day[d][0] for d in sorted(by_day) if by_day[d]]
    title = dates.month_name(month, lang)
    return Card(
        title=title[:1].upper() + title[1:],
        kicker=ui.tr(lang, "special days"),
        lines=tuple(f"{e['day']} · {e['name']}" for e in firsts[:4]),
        pictures=_pictures(firsts),
    )


def for_calendar(c: dict, lang: str = SOURCE_LANG) -> Card:
    lang = ui.page_lang(lang)
    n = c["event_count"]
    count = ui.trn(lang, "{n} event", "{n} events", n, n=format_decimal(n, locale=ui.locale(lang)))
    picture = _emoji_picture(c["emoji"])
    return Card(
        title=c["title"],
        kicker=f"{ui.tr(lang, 'calendar')} · {count}",
        text=c["blurb"] or "",
        pictures=(picture,) if picture else (),
    )


def best(*cards: Card) -> Card:
    """The first card whose words can all be drawn, else the first whose title can (the rest is
    left off), else the site's. Pass the translated card first, then the untranslated one."""
    for c in cards:
        if all(drawable(s) for s in (c.title, c.text, *c.lines) if s):
            return c
    return next((c for c in cards if drawable(c.title)), site())


def url(path: str, card: Card, lang: str = SOURCE_LANG) -> str:
    """The og:image URL of the card served at `/card/<path>.jpg`. `card` only sets the version,
    so sites fetch the picture again once its content changes."""
    path = i18n.lang_path(lang, f"/card/{quote(path, safe='/@')}.jpg")
    return f"{settings.url(path)}?v={card.version}"


# --------------------------------------------------------------------------------- text

# What the two files of each font cover, from assets/fonts.css (the latin-ext one first).
_EXT = (
    (0x100, 0x130), (0x132, 0x151), (0x154, 0x2BA), (0x2BD, 0x2C5), (0x2C7, 0x2CC),
    (0x2CE, 0x2D7), (0x2DD, 0x2FF), (0x1D00, 0x1DBF), (0x1E00, 0x1E9F), (0x1EF2, 0x1EFF),
    (0x2020, 0x2020), (0x20A0, 0x20AB), (0x20AD, 0x20C4), (0x2113, 0x2113),
)  # fmt: skip
_BASIC = (
    (0x20, 0x7E), (0xA0, 0xFF), (0x131, 0x131), (0x152, 0x153), (0x2BB, 0x2BC), (0x2C6, 0x2C6),
    (0x2DA, 0x2DA), (0x2DC, 0x2DC), (0x2010, 0x2027), (0x2030, 0x203A), (0x2044, 0x2044),
    (0x20AC, 0x20AC), (0x2122, 0x2122), (0x2212, 0x2212),
)  # fmt: skip


def _within(char: str, ranges: tuple[tuple[int, int], ...]) -> bool:
    return any(lo <= ord(char) <= hi for lo, hi in ranges)


def _clean(text: str) -> str:
    """Composed letters, plain spaces, and no emoji or invisible characters."""
    text = unicodedata.normalize("NFC", text)
    text = "".join(
        c for c in text if _within(c, _BASIC) or unicodedata.category(c) not in ("So", "Sk", "Cf")
    )
    return re.sub(r"\s+", " ", text).strip()


def drawable(text: str) -> bool:
    """Whether the card fonts have every letter of `text` (and there is any)."""
    text = _clean(text)
    return bool(text) and all(_within(c, _BASIC) or _within(c, _EXT) for c in text)


@dataclass(frozen=True, slots=True)
class Style:
    font: str  # file name in static/fonts, without "-latin.woff2"
    axes: tuple[int, ...]  # in the font's own order, see `_load`
    size: int
    tracking: float = 0.0  # letter spacing, in em
    leading: float = 1.2


def _fraunces(size: int, weight: int = 750, leading: float = 1.04) -> Style:
    return Style("fraunces-normal", (144, weight, 100), size, -0.015, leading)


KICKER = Style("libre-franklin-normal", (700,), 25, 0.12)
FOOT = Style("libre-franklin-normal", (650,), 23, 0.02)
TEXT = Style("newsreader-normal", (420, 32), 32, 0, 1.28)
LINE = Style("newsreader-normal", (480, 32), 36, 0, 1.36)


@lru_cache(maxsize=64)
def _load(font: str, subset: str, axes: tuple[int, ...], size: int) -> ImageFont.FreeTypeFont:
    face = ImageFont.truetype(str(STATIC / "fonts" / f"{font}-{subset}.woff2"), size)
    face.set_variation_by_axes(list(axes))
    return face


def _face(style: Style, char: str) -> ImageFont.FreeTypeFont:
    subset = "latin" if _within(char, _BASIC) else "latin-ext"
    return _load(style.font, subset, style.axes, style.size)


def _advances(text: str, style: Style) -> list[float]:
    """How far each character moves the pen. Pillow only reads kerning with libraqm, which its
    wheels leave out, so the one pair that shows at headline sizes (To, Ta) is done by hand."""
    out = [_face(style, c).getlength(c) + style.tracking * style.size for c in text]
    for i, (a, b) in enumerate(zip(text, text[1:], strict=False)):
        if a == "T" and b in "aeoąęėuųūr":
            out[i] -= 0.05 * style.size
    return out


def _measure(text: str, style: Style) -> float:
    return sum(_advances(text, style)) - style.tracking * style.size


def _write(
    draw: ImageDraw.ImageDraw, x: float, y: float, text: str, style: Style, fill: str
) -> float:
    """`text` with its baseline at `y`; returns where it ends."""
    for char, advance in zip(text, _advances(text, style), strict=True):
        draw.text((x, y), char, font=_face(style, char), fill=fill, anchor="ls")
        x += advance
    return x


def _shorten(text: str, style: Style, width: float) -> str:
    """`text` cut to `width` with an ellipsis, whether or not it would have fitted."""
    room = width - _measure("…", style)
    end = 0
    for advance in _advances(text, style):
        room -= advance
        if room < 0:
            break
        end += 1
    return text[:end].rstrip(" ,.;:–-") + "…"


def _wrap(text: str, style: Style, width: float, most: int) -> tuple[list[str], bool]:
    """Lines of at most `width`, at most `most` of them, and whether all of it fitted whole (no
    cut text, no word wider than a line)."""
    out: list[str] = []
    line = ""
    words = text.split(" ")
    for i, word in enumerate(words):
        longer = f"{line} {word}".strip()
        if _measure(longer, style) <= width:
            line = longer
            continue
        if not line:  # one word wider than the line
            return [*out, _shorten(word, style, width)], False
        if len(out) == most - 1:
            return [*out, _shorten(" ".join([line, *words[i:]]), style, width)], False
        out.append(line)
        line = word
        if _measure(word, style) > width:
            return [*out, _shorten(word, style, width)], False
    return [*out, line], True


def _headline(text: str, width: float, sizes: Iterable[int], most: int) -> tuple[list[str], Style]:
    """The headline in the biggest size that shows all of it."""
    lines: list[str] = []
    style = _fraunces(40)
    for size in sizes:
        style = _fraunces(size)
        lines, whole = _wrap(text, style, width, most)
        if whole:
            break
    return lines, style


# ------------------------------------------------------------------------------ drawing


def _bezier(a, b, c, d, steps: int = 24) -> list[tuple[float, float]]:
    return [
        tuple(
            (1 - t) ** 3 * a[k]
            + 3 * (1 - t) ** 2 * t * b[k]
            + 3 * (1 - t) * t**2 * c[k]
            + t**3 * d[k]
            for k in (0, 1)
        )
        for t in (i / steps for i in range(steps))
    ]


def _sparkle(sheet: Image.Image, cx: float, cy: float, size: float) -> None:
    """The masthead's mark (the same path as base.html.jinja's)."""
    quarter = _bezier((0, -46), (4, -14), (14, -4), (46, 0))
    points = []
    for _ in range(4):
        points += quarter
        quarter = [(-y, x) for x, y in quarter]
    big = 4  # Pillow draws polygons without antialiasing
    edge = round(size * big)
    mask = Image.new("L", (edge, edge))
    ImageDraw.Draw(mask).polygon(
        [((x + 50) * edge / 100, (y + 50) * edge / 100) for x, y in points], fill=255
    )
    mask = mask.resize((round(size), round(size)), Image.LANCZOS)
    sheet.paste(BLUE, (round(cx - size / 2), round(cy - size / 2)), mask)


@cache
def _tint(edge: int) -> Image.Image:
    """The square of half-strength blue dots pictures sit on (`.photo .plate` in app.css)."""
    big, step = 4, 14
    n = edge // step
    mask = Image.new("L", (edge * big, edge * big))
    draw = ImageDraw.Draw(mask)
    r = 1.45 * big
    pitch = edge * big / n
    for row in range(n):
        for col in range(row % 2, n, 2):
            x, y = (col + 0.5) * pitch, (row + 0.5) * pitch
            draw.ellipse((x - r, y - r, x + r, y + r), fill=128)
    mask = mask.resize((edge, edge), Image.LANCZOS)
    tile = Image.new("RGB", (edge, edge), "white")
    tile.paste(BLUE, (0, 0), mask)
    return tile


def _multiply(sheet: Image.Image, im: Image.Image, x: int, y: int) -> None:
    """Print `im` on the paper: its white is the paper's colour."""
    box = (x, y, x + im.width, y + im.height)
    sheet.paste(ImageChops.multiply(sheet.crop(box), im), box)


def _picture(sheet: Image.Image, path: str, x: int, y: int, edge: int, fill: float) -> None:
    _multiply(sheet, _tint(edge), x, y)
    size = round(edge * fill)
    try:
        with Image.open(STATIC / path) as im:
            printed = im.convert("RGB").resize((size, size), Image.LANCZOS)
    except OSError:  # a half-written print: the card is still worth having without it
        log.warning("can't read the printed picture %s", path)
        return
    _multiply(sheet, printed, x + (edge - size) // 2, y + (edge - size) // 2)


@cache
def _paper() -> Image.Image:
    sheet = Image.new("RGB", (WIDTH, HEIGHT), PAPER)
    with Image.open(STATIC / "paper.webp") as im:
        tile = im.convert("RGB").resize((512, 512), Image.LANCZOS)
    for x in range(0, WIDTH, 512):
        for y in range(0, HEIGHT, 512):
            sheet.paste(tile, (x, y))
    return sheet


MARGIN = 56
TOP = 122  # below the masthead
FOOT_AT = HEIGHT - 66  # the rule above the foot line
PLATE = 380


def _masthead(sheet: Image.Image, draw: ImageDraw.ImageDraw) -> None:
    style = Style("fraunces-normal", (144, 850, 100), 58, -0.025)
    gap = 54
    left, right = "Celebrate", "Today"
    total = _measure(left, style) + gap + _measure(right, style)
    x = _write(draw, (WIDTH - total) / 2, 82, left, style, INK)
    _sparkle(sheet, x + gap / 2, 64, 36)
    _write(draw, x + gap, 82, right, style, INK)
    draw.rectangle((MARGIN, 106, WIDTH - MARGIN - 1, 107), fill=INK)
    draw.rectangle((MARGIN, 111, WIDTH - MARGIN - 1, 111), fill=INK)


def _draw(card: Card) -> Image.Image:
    sheet = _paper().copy()
    draw = ImageDraw.Draw(sheet)
    _masthead(sheet, draw)

    draw.rectangle((MARGIN, FOOT_AT, WIDTH - MARGIN - 1, FOOT_AT), fill=INK)
    _write(draw, MARGIN, FOOT_AT + 38, SITE_NAME, FOOT, INK)
    if card.title != MOTTO:
        motto = Style("newsreader-italic", (420, 24), 25)
        at = WIDTH - MARGIN - _measure(MOTTO, motto)
        _write(draw, at, FOOT_AT + 38, MOTTO, motto, INK_SOFT)

    body_top, body_height = TOP, FOOT_AT - TOP
    x = MARGIN
    if card.pictures:
        y = body_top + (body_height - PLATE) // 2
        if len(card.pictures) == 4:
            gap = 12
            edge = (PLATE - gap) // 2
            for i, path in enumerate(card.pictures):
                at = (x + i % 2 * (edge + gap), y + i // 2 * (edge + gap))
                _picture(sheet, path, *at, edge, 0.8)
        else:
            _picture(sheet, card.pictures[0], x, y, PLATE, 0.8)
        x += PLATE + 48
    width = WIDTH - MARGIN - x

    # Set everything first, then centre the block beside the picture.
    kicker = _clean(card.kicker).upper()
    if kicker and _measure(kicker, KICKER) > width:
        kicker = _shorten(kicker, KICKER, width)
    text, entries = _clean(card.text), [_clean(line) for line in card.lines if drawable(line)]
    has_body = bool(entries) or drawable(text)
    title, head = _headline(
        _clean(card.title), width, range(88, 43, -4), 3 if has_body else 4
    )  # fmt: skip
    body: list[str] = []
    style = TEXT
    if entries:
        style = LINE
        body = [e if _measure(e, style) <= width else _shorten(e, style, width) for e in entries]
    elif has_body:
        used = (52 if kicker else 0) + len(title) * head.size * head.leading + 22
        room = int((body_height - 52 - used) // (style.size * style.leading))
        if room > 0:
            body, _ = _wrap(text, style, width, min(room, 5))

    height = len(title) * head.size * head.leading
    height += 52 if kicker else 0
    height += 22 + len(body) * style.size * style.leading if body else 0
    y = body_top + (body_height - height) / 2
    if kicker:
        _write(draw, x, y + 24, kicker, KICKER, BLUE)
        y += 52
    for i, line in enumerate(title):
        base = y + head.size * 0.8
        if i == len(title) - 1:  # the highlighter, under the last line
            end = x + _measure(line, head) + 6
            marker = (x - 6, base - head.size * 0.16, end, base + head.size * 0.12)
            draw.rectangle(marker, fill=MARKER)
        _write(draw, x, base, line, head, INK)
        y += head.size * head.leading
    y += 22
    for line in body:
        _write(draw, x, y + style.size * 0.85, line, style, INK_SOFT)
        y += style.size * style.leading
    return sheet


_lock = threading.Lock()  # FreeType faces are shared and not thread-safe


@lru_cache(maxsize=128)
def _jpeg(card: Card) -> bytes:
    out = io.BytesIO()
    _draw(card).save(out, "JPEG", quality=86, optimize=True, progressive=True)
    return out.getvalue()


def render(card: Card) -> bytes:
    """The card as a JPEG (every site takes one, and it is a third of the PNG). One at a time;
    recent ones are kept in memory, and Cloudflare keeps them after that."""
    with _lock:
        return _jpeg(card)
