"""Print the newsprint paper tile (`celebratetoday/static/paper.webp`).

A seamless tile of the prototype's paper shader, baked with the lamp fixed at the top left:
gentle cockling, fibres laid across the sheet, and grain, lit so the relief shades the paper by
a few percent at most (text sits on it). Committed; rerun only to change the look:
  uv run --group press python scripts/paper_texture.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

TILE = 512
PAPER = np.array([0xF0, 0xED, 0xE6], np.float32) / 255
OUT = Path(__file__).resolve().parent.parent / "celebratetoday" / "static" / "paper.webp"
rng = np.random.default_rng(20261220)


def periodic_noise(cells_x: int, cells_y: int) -> np.ndarray:
    """Smooth value noise that wraps at the tile edges: a random lattice, smoothstep-blended."""
    lattice = rng.random((cells_y, cells_x)).astype(np.float32)
    ys, xs = np.mgrid[0:TILE, 0:TILE].astype(np.float32)
    fx, fy = xs * cells_x / TILE, ys * cells_y / TILE
    x0, y0 = np.floor(fx).astype(int), np.floor(fy).astype(int)
    tx, ty = fx - x0, fy - y0
    tx, ty = tx * tx * (3 - 2 * tx), ty * ty * (3 - 2 * ty)
    x0, y0 = x0 % cells_x, y0 % cells_y
    x1, y1 = (x0 + 1) % cells_x, (y0 + 1) % cells_y
    top = lattice[y0, x0] * (1 - tx) + lattice[y0, x1] * tx
    bot = lattice[y1, x0] * (1 - tx) + lattice[y1, x1] * tx
    return top * (1 - ty) + bot * ty


def main() -> None:
    h = (
        periodic_noise(4, 8) * 0.6  # very gentle cockling
        + periodic_noise(46, 180) * 0.22  # fibres, laid roughly across the sheet
        + periodic_noise(410, 410) * 0.14  # grain
        + periodic_noise(256, 256) * 0.07
    )
    hx = (np.roll(h, -1, 1) - np.roll(h, 1, 1)) * 1.1
    hy = (np.roll(h, -1, 0) - np.roll(h, 1, 0)) * 1.1
    n = np.stack([-hx, -hy, np.ones_like(h)], -1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    light = np.array([-0.55, -0.45, 0.70], np.float32)  # from the top left, fairly high
    light /= np.linalg.norm(light)
    relief = np.clip((n @ light - light[2]) * 0.6, -0.035, 0.025)
    col = PAPER * (1 + relief[..., None]) * (1 - 0.012 * periodic_noise(2, 2)[..., None])
    Image.fromarray((np.clip(col, 0, 1) * 255 + 0.5).astype(np.uint8), "RGB").save(
        OUT, "WEBP", quality=88, method=6
    )
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
