"""Print every Pebble emoji as a newsprint press photo.

Each emoji the watch can draw (`celebratetoday/emoji_allowlist.json`) is drawn with Noto Color
Emoji and screened into four muted process inks (cyan, magenta, yellow, key), the way a
newspaper prints a colour photo: dots on rotated grids, a hair of misregistration, a little ink
spread. The page lays them over the paper with `mix-blend-mode: multiply`, so white is "no ink".

Two outputs per emoji, named by codepoint (`1F514.webp`):
  press/  the halftone, for photos (lead story, story cards, features)
  flat/   the plain Noto glyph, small, for places too small to hold a dot screen (chips, the
          calendar grid). Same artwork on every device, unlike the visitor's emoji font.

With --cache DIR finished prints are kept there under a hash of everything that shapes them (the
artwork, this code, the library versions), so the next image build only prints what changed.

Runs at image build time (Dockerfile `emoji` stage) and locally:
  uv run --group press python scripts/press_emoji.py --font "$NOTO_EMOJI" --out build/emoji
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import PIL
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


def digest(*parts: str | bytes) -> str:
    h = hashlib.sha256()
    for part in parts:
        raw = part.encode() if isinstance(part, str) else part
        h.update(len(raw).to_bytes(8) + raw)
    return h.hexdigest()


def recipe(*extra: str | bytes) -> str:
    """What shapes a print apart from its artwork: this code, the libraries, and `extra`."""
    return digest(Path(__file__).read_bytes(), PIL.__version__, np.__version__, *extra)


def cache_get(cache: Path | None, key: str, press_to: Path, flat_to: Path) -> bool:
    """Copy a finished pair of prints out of the cache; False when it isn't there."""
    if not cache:
        return False
    pair = [(cache / f"{key}.press.webp", press_to), (cache / f"{key}.flat.webp", flat_to)]
    if not all(kept.exists() for kept, _ in pair):
        return False
    for kept, to in pair:
        shutil.copyfile(kept, to)
    return True


def cache_put(cache: Path | None, key: str, press_from: Path, flat_from: Path) -> None:
    if not cache:
        return
    for kind, made in (("press", press_from), ("flat", flat_from)):
        tmp = cache / f"{key}.{kind}.{os.getpid()}.tmp"
        shutil.copyfile(made, tmp)
        tmp.replace(cache / f"{key}.{kind}.webp")  # whole or not at all, if a build is stopped


def cache_prune(cache: Path | None, keys: set[str]) -> None:
    """Forget prints this run had no use for, so the cache stays the size of the set."""
    for f in cache.iterdir() if cache else ():
        if f.name.split(".")[0] not in keys:
            f.unlink(missing_ok=True)


def work(args: tuple[str, int, str, int, int, Path | None, str]) -> tuple[bool, bool]:
    """Print one emoji. (the font has it, it was printed now rather than taken from the cache)"""
    font_path, cp, out, size, flat_size, cache, key = args
    name = f"{cp:04X}.webp"
    press_to, flat_to = Path(out) / "press" / name, Path(out) / "flat" / name
    if cache_get(cache, key, press_to, flat_to):
        return True, False
    g = glyph(ImageFont.truetype(font_path, NOTO_PX), cp)
    if g is None:
        return False, False
    press(g, size).save(press_to, "WEBP", quality=72, method=6)
    g.resize((flat_size, flat_size), Image.LANCZOS).save(flat_to, "WEBP", lossless=True, method=6)
    cache_put(cache, key, press_to, flat_to)
    return True, True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--font", required=True, help="NotoColorEmoji.ttf")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--size", type=int, default=480, help="press photo edge, px")
    ap.add_argument("--flat-size", type=int, default=72, help="flat glyph edge, px")
    ap.add_argument("--only", help="comma-separated emoji to render (for trying things out)")
    ap.add_argument("--cache", type=Path, help="keep finished prints here for the next run")
    args = ap.parse_args()
    if args.cache:
        args.cache.mkdir(parents=True, exist_ok=True)
    for sub in ("press", "flat"):
        (args.out / sub).mkdir(parents=True, exist_ok=True)
    cps = [ord(c) for c in args.only.split(",")] if args.only else codepoints()
    made_by = recipe(Path(args.font).read_bytes(), f"{args.size} {args.flat_size}")
    keys = [digest(made_by, f"{cp:04X}") for cp in cps]
    jobs = [
        (args.font, cp, str(args.out), args.size, args.flat_size, args.cache, key)
        for cp, key in zip(cps, keys, strict=True)
    ]
    with ProcessPoolExecutor() as pool:
        done = list(pool.map(work, jobs, chunksize=8))
    if not args.only:
        cache_prune(args.cache, set(keys))
    missing = [f"{cp:04X}" for cp, (found, _) in zip(cps, done, strict=True) if not found]
    new = sum(printed for _, printed in done)
    kept = len(cps) - len(missing) - new
    print(f"printed {new} of {len(cps)} emoji into {args.out} ({kept} from the cache)")
    if missing:
        print("no colour glyph for: " + " ".join(missing), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
