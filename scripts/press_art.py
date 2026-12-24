"""Print the event drawings (seed/art/<calendar>/<slug>.svg) the way press_emoji.py prints emoji.

Same two outputs, by the drawing's name: press/<calendar>/<slug>.webp is the newsprint halftone,
flat/<calendar>/<slug>.webp the plain drawing for small places. Drawings that are already printed
are skipped, and --cache keeps prints between image builds (see press_emoji.py). Needs
`rsvg-convert` (librsvg).

Runs at image build time (Dockerfile `art` stage) and locally:
  uv run --group press python scripts/press_art.py --out celebratetoday/static/art
"""

from __future__ import annotations

import argparse
import io
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))

import press_emoji  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def art(svg: Path) -> Image.Image:
    """The drawing on a transparent square, cropped and centred like `press_emoji.glyph`."""
    run = subprocess.run(
        ["rsvg-convert", "-w", "1024", "-h", "1024", str(svg)], capture_output=True, check=False
    )
    if run.returncode:
        raise RuntimeError("rsvg-convert: " + run.stderr.decode(errors="replace").strip()[:300])
    im = Image.open(io.BytesIO(run.stdout)).convert("RGBA")
    box = im.getchannel("A").getbbox()
    if not box:
        raise RuntimeError("the drawing is empty")
    im = im.crop(box)
    scale = 512 / max(im.size)
    size = [max(1, round(x * scale)) for x in im.size]
    im = im.resize(size, Image.LANCZOS)
    out = Image.new("RGBA", (544, 544), (0, 0, 0, 0))
    out.paste(im, ((544 - im.width) // 2, (544 - im.height) // 2))
    return out


def print_one(svg: Path, out: Path, cache: Path | None = None, key: str = "") -> bool:
    """Write both images for one drawing; False when they were already up to date or cached."""
    name = f"{svg.parent.name}/{svg.stem}.webp"
    press, flat = out / "press" / name, out / "flat" / name
    newest = svg.stat().st_mtime
    if all(p.exists() and p.stat().st_mtime >= newest for p in (press, flat)):
        return False
    for p in (press, flat):
        p.parent.mkdir(parents=True, exist_ok=True)
    if press_emoji.cache_get(cache, key, press, flat):
        return False
    drawing = art(svg)
    press_emoji.press(drawing, 480).save(press, "WEBP", quality=72, method=6)
    drawing.resize((72, 72), Image.LANCZOS).save(flat, "WEBP", lossless=True, method=6)
    press_emoji.cache_put(cache, key, press, flat)
    return True


def cache_keys(svgs: list[Path]) -> list[str]:
    rsvg = subprocess.run(["rsvg-convert", "--version"], capture_output=True, check=True).stdout
    made_by = press_emoji.recipe(Path(__file__).read_bytes(), rsvg)
    return [press_emoji.digest(made_by, s.read_bytes()) for s in svgs]


def print_all(src: Path, out: Path, cache: Path | None = None) -> tuple[int, int]:
    """Print every drawing, remove prints of drawings that are gone. (printed, total)"""
    svgs = sorted(src.glob("*/*.svg"))
    names = {f"{s.parent.name}/{s.stem}" for s in svgs}
    for old in out.glob("*/*/*.webp"):
        if f"{old.parent.name}/{old.stem}" not in names:
            old.unlink()
    if cache:
        cache.mkdir(parents=True, exist_ok=True)
    n = len(svgs)
    keys = cache_keys(svgs) if cache else [""] * n
    with ProcessPoolExecutor() as pool:
        done = list(pool.map(print_one, svgs, [out] * n, [cache] * n, keys, chunksize=8))
    press_emoji.cache_prune(cache, set(keys))
    return sum(done), len(svgs)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", type=Path, default=ROOT / "seed" / "art")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cache", type=Path, help="keep finished prints here for the next run")
    args = ap.parse_args()
    for sub in ("press", "flat"):
        (args.out / sub).mkdir(parents=True, exist_ok=True)
    printed, total = print_all(args.src, args.out, args.cache)
    print(f"printed {printed} of {total} drawings into {args.out} (the rest were ready)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
