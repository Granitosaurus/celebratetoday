"""Emoji-art bake-off: redraw a Noto emoji per event with several OpenRouter image models.

uv run --group press python bake.py --models a,b --events slug1,slug2 --out DIR
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageFont

REPO = Path("/home/dex/projects/celebratetoday.app")
sys.path.insert(0, str(REPO / "scripts"))
import press_emoji  # noqa: E402

CHAT = {"google/gemini-3.1-flash-lite-image", "google/gemini-2.5-flash-image",
        "black-forest-labs/flux.2-klein-4b", "bytedance-seed/seedream-5-0-flash"}
FONT = "/nix/store/91kpdlxpq6xrjabs6vbyj7lf79x8syac-NotoColorEmoji.ttf"

EVENTS = {
    "canary": ("🐦", "Atlantic canary", "a small wild finch, dull yellow-green with a brown-streaked back, grey-green wings, short pale conical beak, pink legs"),
    "cock-of-the-rock": ("🐦", "Andean cock-of-the-rock", "a plump bird with brilliant orange-red plumage, a big half-disc crest that hides its beak, black wings with pale grey patches"),
    "sarus-crane": ("🐦", "Sarus crane", "a very tall grey crane standing on long pink legs, long neck, bare bright red head and upper neck"),
    "paddlefish": ("🐟", "American paddlefish", "a grey shark-like fish seen from the side, with a long flat paddle-shaped snout a third of its body length"),
    "capybara": ("🐾", "Capybara", "a large brown rodent seen from the side, blunt boxy head, small round ears, no tail, calm expression"),
    "chameleon": ("🦎", "Jackson's chameleon", "a bright green chameleon with three long horns on its head and a curled tail, gripping a twig"),
    "rambutan": ("🍒", "Rambutan", "a round red rambutan fruit covered in soft hair-like spines, with a second one peeled open showing white translucent flesh"),
    "kohlrabi": ("🥬", "Kohlrabi", "a pale green kohlrabi bulb with a few long stems and leaves sprouting from its top and sides"),
}

PROMPT = (
    "Redraw the attached emoji as a new emoji of a {name}: {brief}. "
    "Keep the exact art style of the attached image (Google Noto Color Emoji: smooth flat vector "
    "shapes, soft gradient shading, no outlines, cute and simple). One subject, centred, filling "
    "most of the square, on a plain pure white background. No text, no shadow, no frame."
)


def key() -> str:
    for line in (REPO / ".env").read_text().splitlines():
        if line.startswith("CT_OPEN_ROUTER_KEY="):
            return line.split("=", 1)[1].strip().strip("'\"")
    raise SystemExit("CT_OPEN_ROUTER_KEY missing from .env")


def base_glyph(ch: str) -> Image.Image:
    font = ImageFont.truetype(FONT, press_emoji.NOTO_PX)
    return press_emoji.glyph(font, ord(ch))


def as_input(g: Image.Image) -> str:
    """The glyph upscaled on white, as a PNG data URL."""
    big = g.resize((512, 512), Image.LANCZOS)
    bg = Image.new("RGB", big.size, "white")
    bg.paste(big, (0, 0), big)
    buf = io.BytesIO()
    bg.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def fit(im: Image.Image, size: int = 136) -> Image.Image:
    """Crop the generated picture to its non-white subject and centre it like press_emoji.glyph."""
    rgb = im.convert("RGB")
    a = np.asarray(rgb).astype(int)
    mask = (255 - a.min(axis=2)) > 18
    ys, xs = np.nonzero(mask)
    if len(xs):
        rgb = rgb.crop((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1))
    rgb.thumbnail((size * 4 - 32, size * 4 - 32), Image.LANCZOS)
    out = Image.new("RGBA", (size * 4, size * 4), (255, 255, 255, 255))
    out.paste(rgb, ((out.width - rgb.width) // 2, (out.height - rgb.height) // 2))
    return out


def call(model: str, slug: str, out: Path, api_key: str) -> dict:
    ch, name, brief = EVENTS[slug]
    dest = out / model.replace("/", "__")
    dest.mkdir(parents=True, exist_ok=True)
    if (dest / f"{slug}.json").exists():
        return json.loads((dest / f"{slug}.json").read_text())
    prompt = PROMPT.format(name=name, brief=brief)
    ref = {"type": "image_url", "image_url": {"url": as_input(base_glyph(ch))}}
    chat = model in CHAT
    if chat:
        url_ = "https://openrouter.ai/api/v1/chat/completions"
        body = {
            "model": model,
            "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, ref]}],
            "modalities": ["image", "text"] if model.startswith(("google/", "openai/")) else ["image"],
            "image_config": {"aspect_ratio": "1:1"},
            "usage": {"include": True},
        }
    else:
        url_ = "https://openrouter.ai/api/v1/images"
        body = {"model": model, "prompt": prompt, "input_references": [ref],
                "aspect_ratio": "1:1", "n": 1, "output_format": "png"}
        if model.startswith("openai/"):
            body["quality"] = "low"
    req = urllib.request.Request(
        url_,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
                 "X-Title": "emoji-bakeoff"},
    )
    t = time.time()
    rec = {"model": model, "slug": slug}
    try:
        with urllib.request.urlopen(req, timeout=240) as r:
            resp = json.load(r)
    except urllib.error.HTTPError as e:
        rec["error"] = f"HTTP {e.code}: {e.read().decode()[:300]}"
        return rec
    except Exception as e:  # noqa: BLE001
        rec["error"] = repr(e)[:300]
        return rec
    rec["secs"] = round(time.time() - t, 1)
    rec["cost"] = (resp.get("usage") or {}).get("cost")
    try:
        if chat:
            url = resp["choices"][0]["message"]["images"][0]["image_url"]["url"].split(",", 1)[1]
        else:
            url = resp["data"][0]["b64_json"]
    except (KeyError, IndexError, TypeError):
        rec["error"] = "no image: " + json.dumps(resp)[:300]
        return rec
    raw = Image.open(io.BytesIO(base64.b64decode(url)))
    raw.save(dest / f"{slug}.raw.png")
    rec["size"] = raw.size
    press_emoji.press(fit(raw), 480).save(dest / f"{slug}.press.png")
    (dest / f"{slug}.json").write_text(json.dumps(rec))
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", required=True)
    ap.add_argument("--events", default=",".join(EVENTS))
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    api_key = key()
    # the base glyphs, pressed, for comparison
    b = args.out / "base"
    b.mkdir(parents=True, exist_ok=True)
    for slug, (ch, _, _) in EVENTS.items():
        g = base_glyph(ch)
        press_emoji.press(g, 480).save(b / f"{slug}.press.png")
        g.save(b / f"{slug}.raw.png")
    jobs = [(m, s) for m in args.models.split(",") for s in args.events.split(",")]
    with ThreadPoolExecutor(8) as pool:
        recs = list(pool.map(lambda j: call(j[0], j[1], args.out, api_key), jobs))
    total = 0.0
    for r in recs:
        total += r.get("cost") or 0
        print(json.dumps(r))
    print(f"TOTAL ${total:.4f}")


if __name__ == "__main__":
    main()
