"""Contact sheet: rows = events, columns = base + models; each cell raw over pressed."""
import sys, json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
out = Path(sys.argv[1]); slugs = sys.argv[2].split(","); models = sys.argv[3].split(",")
C = 200
cols = ["base"] + [m.replace("/", "__") for m in models]
sheet = Image.new("RGB", (len(cols) * C, 30 + len(slugs) * C * 2), "#f4efe4")
d = ImageDraw.Draw(sheet)
f = ImageFont.load_default(13)
for i, c in enumerate(cols):
    d.text((i * C + 4, 8), c.split("__")[-1][:28], fill="black", font=f)
    for j, s in enumerate(slugs):
        for k, kind in enumerate(("raw", "press")):
            p = out / c / f"{s}.{kind}.png"
            if not p.exists(): continue
            im = Image.open(p).convert("RGBA"); im.thumbnail((C - 8, C - 8))
            bg = Image.new("RGB", im.size, "white"); bg.paste(im, (0, 0), im)
            sheet.paste(bg, (i * C + 4, 30 + j * 2 * C + k * C + 4))
        if c != "base" and (out / c / f"{s}.json").exists():
            r = json.loads((out / c / f"{s}.json").read_text())
            d.text((i * C + 6, 30 + j * 2 * C + 6), f"${r.get('cost') or 0:.3f} {r.get('secs')}s", fill="red", font=f)
sheet.save(sys.argv[4])
