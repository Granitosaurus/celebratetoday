"""Print every Pebble emoji as a newsprint press photo.

Each emoji the watch can draw (`celebratetoday/emoji_allowlist.json`) is drawn with Noto Color
Emoji and screened into four muted process inks (cyan, magenta, yellow, key), the way a
newspaper prints a colour photo: dots on rotated grids, a hair of misregistration, a little ink
spread. The page lays them over the paper with `mix-blend-mode: multiply`, so white is "no ink".

Two outputs per emoji, named by codepoint (`1F514.webp`):
  press/  the halftone, for photos (lead story, story cards, features)
  flat/   the plain Noto glyph, small, for places too small to hold a dot screen (chips, the
          calendar grid). Same artwork on every device, unlike the visitor's emoji font.

Runs at image build time (Dockerfile `emoji` stage) and locally:
  uv run --group press python scripts/press_emoji.py --font "$NOTO_EMOJI" --out build/emoji
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ALLOWLIST = ROOT / "celebratetoday" / "emoji_allowlist.json"

# Muted process inks (sRGB 0..1). Multiplied onto white, overlaps mix like ink on newsprint.
INKS = {
    "y": (232 / 255, 196 / 255, 92 / 255),
    "m": (200 / 255, 104 / 255, 120 / 255),
    "c": (64 / 255, 140 / 255, 170 / 255),
    "k": (42 / 255, 38 / 255, 34 / 255),
}
# Classic screen angles; yellow at 0 hides best, key at 45 reads as the image.
ANGLES = {"y": 0.0, "m": 75.0, "c": 15.0, "k": 45.0}
NOTO_PX = 109  # the only size Noto Color Emoji's bitmap strike comes in


def codepoints() -> list[int]:
    ranges = json.loads(ALLOWLIST.read_text())
    return [cp for lo, hi in ranges for cp in range(int(lo, 16), int(hi, 16) + 1)]


def glyph(font: ImageFont.FreeTypeFont, cp: int) -> Image.Image | None:
    """The emoji on a transparent square, or None when the font has no colour glyph for it."""
    work, size = 260, 136
    im = Image.new("RGBA", (work, work), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    ch = chr(cp)
    # The bare character first. Text-default codepoints (e.g. U+2747) may need VS16 to pick the
    # colour glyph, but without raqm (Pillow's wheels) VS16 is laid out as a second glyph beside
    # the emoji, so it is only the fallback, and the result is recentred on its own bounds.
    for text in (ch, ch + "\N{VARIATION SELECTOR-16}"):
        im.paste((0, 0, 0, 0), (0, 0, work, work))
        d.text((work / 2, work / 2), text, font=font, embedded_color=True, anchor="mm")
        if im.getbbox():
            break
    else:
        return None
    a = np.asarray(im)[..., 3]
    if (a > 0).mean() * (work / size) ** 2 <= 0.002:
        return None
    art = im.crop(im.getbbox())
    if max(art.size) > size - 8:
        art.thumbnail((size - 8, size - 8), Image.LANCZOS)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(art, ((size - art.width) // 2, (size - art.height) // 2), art)
    return out


def plates(rgba: np.ndarray) -> dict[str, np.ndarray]:
    """Ink coverage per plate (0..1) from straight-alpha RGBA in 0..1."""
    r, g, b, a = (rgba[..., i] for i in range(4))
    k = 1 - np.maximum(np.maximum(r, g), b)
    d = np.where(1 - k > 1e-4, 1 - k, 1)
    return {
        "y": (1 - b - k) / d * a * 0.9,
        "m": (1 - g - k) / d * a * 0.85,
        "c": (1 - r - k) / d * a * 0.85,
        "k": np.minimum(1, k * a * 1.1 + 0.04 * a),
    }


def screen(
    cov: np.ndarray, n: int, cell: float, deg: float, shift: tuple[float, float]
) -> np.ndarray:
    """Anti-aliased dot screen: each pixel finds its cell centre on the rotated grid, reads the
    coverage there, and is inked if it falls inside that dot's radius."""
    t = np.deg2rad(deg)
    cs, sn = np.cos(t), np.sin(t)
    ys, xs = np.mgrid[0:n, 0:n].astype(np.float32) + 0.5
    x, y = xs - n / 2 - shift[0], ys - n / 2 - shift[1]
    u, v = (x * cs + y * sn) / cell, (-x * sn + y * cs) / cell
    cu, cv = np.floor(u) + 0.5, np.floor(v) + 0.5
    dist = np.hypot(u - cu, v - cv) * cell
    # back to image space for the sample
    sx = (cu * cs - cv * sn) * cell + n / 2
    sy = (cu * sn + cv * cs) * cell + n / 2
    inside = (sx >= 0) & (sy >= 0) & (sx < n) & (sy < n)
    c = np.zeros_like(dist)
    c[inside] = cov[sy[inside].astype(int), sx[inside].astype(int)]
    c = np.where(c < 0.03, 0, c)
    radius = cell * 0.74 * np.sqrt(np.clip(c, 0, 1))
    return np.clip(radius - dist + 0.5, 0, 1)


def press(g: Image.Image, n: int) -> Image.Image:
    src = np.asarray(g.resize((n, n), Image.LANCZOS)).astype(np.float32) / 255
    out = np.ones((n, n, 3), np.float32)
    cell = n / 46
    mis = n / 560  # misregistration, in pixels
    shifts = {"y": (-mis, 0), "m": (mis, 0), "c": (0, mis), "k": (0, 0)}
    cov = plates(src)
    for p in ("y", "m", "c", "k"):
        dots = screen(cov[p], n, cell, ANGLES[p], shifts[p])[..., None]
        out *= 1 - dots * (1 - np.asarray(INKS[p], np.float32))
    im = Image.fromarray((out * 255 + 0.5).astype(np.uint8), "RGB")
    return im.filter(ImageFilter.GaussianBlur(n / 1400))  # ink spreads into newsprint a little


def work(args: tuple[str, int, str, int, int]) -> str | None:
    font_path, cp, out, size, flat_size = args
    font = ImageFont.truetype(font_path, NOTO_PX)
    g = glyph(font, cp)
    if g is None:
        return f"{cp:04X}"
    name = f"{cp:04X}"
    press(g, size).save(Path(out) / "press" / f"{name}.webp", "WEBP", quality=72, method=6)
    g.resize((flat_size, flat_size), Image.LANCZOS).save(
        Path(out) / "flat" / f"{name}.webp", "WEBP", lossless=True, method=6
    )
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--font", required=True, help="NotoColorEmoji.ttf")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--size", type=int, default=480, help="press photo edge, px")
    ap.add_argument("--flat-size", type=int, default=72, help="flat glyph edge, px")
    ap.add_argument("--only", help="comma-separated emoji to render (for trying things out)")
    args = ap.parse_args()
    for sub in ("press", "flat"):
        (args.out / sub).mkdir(parents=True, exist_ok=True)
    cps = [ord(c) for c in args.only.split(",")] if args.only else codepoints()
    jobs = [(args.font, cp, str(args.out), args.size, args.flat_size) for cp in cps]
    with ProcessPoolExecutor() as pool:
        missing = [m for m in pool.map(work, jobs, chunksize=8) if m]
    print(f"printed {len(cps) - len(missing)} of {len(cps)} emoji into {args.out}")
    if missing:
        print("no colour glyph for: " + " ".join(missing), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
