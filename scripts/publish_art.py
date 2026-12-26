"""Move approved drawings from data/event-art (draw_events.py) into the site.

    uv run --group press python scripts/publish_art.py

Copies each approved SVG to seed/art/<calendar>/<slug>.svg, which is committed, rebuilds
celebratetoday/event_art.json (which event shows which drawing) and prints the images for local
use. Follows the choices made in review_art.py: a drawing marked for redo is taken out, a
rejected one marked "use anyway" goes in. Safe to run again, also while draw_events.py runs.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import draw_events  # noqa: E402
import press_art  # noqa: E402

from celebratetoday import dates, emoji  # noqa: E402
from celebratetoday.slugs import slugify  # noqa: E402

SEED_ART = ROOT / "seed" / "art"
MANIFEST = ROOT / "celebratetoday" / "event_art.json"


def collect(src: Path, dest: Path, choices: dict) -> tuple[int, int]:
    """Bring `dest` in line with the verdicts in `src`. (copied, removed)"""
    copied = removed = 0
    for file in (f for c in draw_events.drawn_calendars(src) for f in sorted(c.glob("*.json"))):
        if file.name.endswith(".spec.json"):
            continue
        name = f"{file.parent.name}/{file.stem}"
        record, choice = json.loads(file.read_text()), choices.get(name, {})
        if "status" not in record:
            continue  # still being drawn; whatever is published stays
        target = dest / f"{name}.svg"
        svg = file.with_name(f"{file.stem}.{len(record['attempts'])}.svg")
        wanted = record["status"] == "approved" or choice.get("use")
        if not wanted or "redo" in choice or draw_events.problems(svg.read_text(), [])[0]:
            if target.exists():
                target.unlink()
                removed += 1
            continue
        if not target.exists() or target.read_bytes() != svg.read_bytes():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(svg, target)
            copied += 1
    return copied, removed


def manifest(art: Path) -> dict[str, list[str]]:
    """ "mm-dd/slug" -> [drawing, the emoji it stands in for], for every seed event with one."""
    out = {}
    for folder in draw_events.drawn_calendars(art):
        have = {p.stem for p in folder.glob("*.svg")}
        for row in draw_events.seed_rows(folder.name):
            drawing, mark = slugify(row["name"]), emoji.normalize(row.get("emoji"))
            if drawing in have and mark:
                day = dates.key(row["month"], row["day"])
                key = f"{day}/{slugify(row['name'], row.get('year'))}"
                out.setdefault(key, [f"{folder.name}/{drawing}", mark])
    return dict(sorted(out.items()))


def drop_unused(art: Path, entries: dict[str, list[str]]) -> int:
    """Take out drawings no event shows: a holiday calendar's copy of a library event, or an
    event without an emoji to stand in for."""
    used = {name for name, _ in entries.values()}
    unused = [
        svg
        for folder in draw_events.drawn_calendars(art)
        for svg in folder.glob("*.svg")
        if f"{folder.name}/{svg.stem}" not in used
    ]
    for svg in unused:
        svg.unlink()
    return len(unused)


def main() -> int:
    copied, removed = collect(draw_events.OUT, SEED_ART, draw_events.load_choices())
    entries = manifest(SEED_ART)
    unused = drop_unused(SEED_ART, entries)
    lines = ",\n".join(
        f"{json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in entries.items()
    )
    MANIFEST.write_text("{\n" + lines + "\n}\n")
    printed, total = press_art.print_all(SEED_ART, ROOT / "celebratetoday" / "static" / "art")
    print(f"{copied} drawings added or changed, {removed} taken out, {total} published")
    print(f"{unused} left out because no event would show them")
    print(f"{len(entries)} events show one; {printed} images printed. Restart the dev server.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
