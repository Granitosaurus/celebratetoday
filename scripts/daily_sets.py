"""Generate the Flowers, Dishes and Minerals calendars: a few entries for every day of the year.

Each list lives in `seed/<set>.jsonl`, one entry per line:
    {"name", "emoji", "wikipedia", "pick", "fact"} and "latin" (flowers) or "country" (dishes)
Only lines with `pick` are used; the others are spares. Each fact comes from the linked English
Wikipedia article. A flower's description opens with its Latin name.

Dates are not seasonal, except the few in PINNED. They are shuffled with a fixed seed, so
re-running gives the same calendar.
Flowers of one genus never share a day or follow each other, dishes of one country never share a
day, and nothing lands on a date where another calendar or the library already has it (Pizza is
not on National Pizza Day). Replacing an entry in its line keeps the other dates, unless the new
one breaks one of these rules.

    python3 scripts/daily_sets.py flowers dishes minerals
    ct calendar import seed/calendars/flowers.json
"""

from __future__ import annotations

import json
import random
import re
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).parent.parent
SEED = 2027
# Entries that belong to a day: name -> (month, day). Skipped if the library already has it there.
PINNED = {
    "flowers": {
        "Silver wattle": (3, 8),  # given to women on International Women's Day
        "White clover": (3, 17),  # the shamrock, on St Patrick's Day
        "European lily of the valley": (5, 1),  # sold in France on 1 May
        "Common St. John's wort": (6, 24),  # St John's Day
        "Mexican marigold": (11, 2),  # Day of the Dead
        "Common poppy": (11, 11),  # Remembrance Day
    },
    "dishes": {
        "Soup joumou": (1, 1),  # Haitian Independence Day
        "King cake": (1, 6),  # Epiphany
        "Haggis": (1, 25),  # Burns Night
        "Crêpe": (2, 2),  # Candlemas
        "Runeberg torte": (2, 5),  # Runeberg Day
        "Ballokume": (3, 14),  # Dita e Verës
        "Crema catalana": (3, 19),  # Saint Joseph's Day
        "Cinnamon roll": (10, 4),  # Cinnamon Roll Day in Sweden
        "Barmbrack": (10, 31),  # Halloween
        "Pan de muerto": (11, 2),  # Day of the Dead
        "Stutenkerl": (12, 6),  # Saint Nicholas Day
        "Gingerbread house": (12, 22),
        "Stollen": (12, 23),
        "Yule log": (12, 24),
        "Christmas pudding": (12, 25),
        "Oliebol": (12, 31),  # eaten in the Netherlands on New Year's Eve
    },
    "minerals": {},
}
SETS = {
    "flowers": {
        "per_day": 2,
        "tags": "plants nature",
        "title": "Flowers",
        "emoji": "🌸",
        "blurb": "Two flowers of the day, all year round, from sunflowers and snowdrops to orchids "
        "and the corpse lily, each with its Latin name and a small fact. Most dates are picked "
        "at random, not by season.",
    },
    "dishes": {
        "per_day": 3,
        "tags": "food culture",
        "title": "Dishes",
        "emoji": "🍲",
        "blurb": "Three dishes of the day, all year round, from pizza, ramen and borscht to "
        "feijoada and khachapuri: food from kitchens all over the world, each with a small fact.",
    },
    "minerals": {
        "per_day": 1,
        "tags": "science nature",
        "title": "Minerals",
        "emoji": "💎",
        "blurb": "The mineral of the day, all year round, from quartz, gold and malachite to rare "
        "crystals few people have seen, with gems and a few famous stones, each with a small fact.",
    },
}


def words(name: str) -> str:
    """A name reduced to what it is about: "National Bagel Day" and "Bagels" -> "bagel"."""
    name = re.sub(r"^(inter)?national | day$|^world ", "", name.lower().strip())
    return name.removesuffix("s")


def taken(own: str) -> set[tuple[str, int, int]]:
    """(subject, month, day) of everything outside this set."""
    out = set()
    files = [p for p in (ROOT / "seed" / "calendars").glob("*.json") if p.stem != own]
    for file in [ROOT / "seed" / "events.json", *sorted(files)]:
        data = json.loads(file.read_text())
        for e in data["events"] if isinstance(data, dict) else data:
            if e.get("month") and e.get("day"):
                out.add((words(e["name"]), e["month"], e["day"]))
    return out


def arrange(key: str, rows: list[dict], days: list[tuple[int, int]]) -> list[dict]:
    """`rows` in calendar order, `per_day` at a time."""
    n, rng, busy = SETS[key]["per_day"], random.Random(SEED), taken(key)
    rows = list(rows)
    rng.shuffle(rows)
    fixed = set()
    for name, day in PINNED[key].items():
        here = next(i for i, r in enumerate(rows) if r["name"] == name)
        there = days.index(day) * n
        if (words(name), *day) not in busy:
            rows[here], rows[there] = rows[there], rows[here]
            fixed.add(there)
    free = [i for i in range(len(rows)) if i not in fixed]

    def kin(r: dict) -> str:
        return r["latin"].split()[0] if key == "flowers" else r.get("country", "")

    def clash(i: int) -> bool:
        day, r = i // n, rows[i]
        if (words(r["name"]), *days[day]) in busy:
            return True
        reach = 1 if key == "flowers" else 0
        near = range((day - reach) * n, (day + reach + 1) * n)
        return bool(kin(r)) and any(
            j % len(rows) != i and kin(rows[j % len(rows)]) == kin(r) for j in near
        )

    for _ in range(100_000):
        i = next((i for i in free if clash(i)), None)
        if i is None:
            return rows
        j = rng.choice(free)
        rows[i], rows[j] = rows[j], rows[i]
    raise SystemExit(f"{key}: found no order that keeps to the rules")


def build(key: str) -> None:
    conf = SETS[key]
    lines = (ROOT / "seed" / f"{key}.jsonl").read_text().splitlines()
    rows = [r for r in map(json.loads, lines) if r["pick"]]
    start = date(2028, 1, 1)  # a leap year
    days = [(d.month, d.day) for d in (start + timedelta(n) for n in range(366))]
    if len(rows) != len(days) * conf["per_day"]:
        raise SystemExit(f"{key}: {len(rows)} picked, {len(days) * conf['per_day']} needed")
    events = [
        {
            "name": r["name"],
            "emoji": r["emoji"],
            "month": days[i // conf["per_day"]][0],
            "day": days[i // conf["per_day"]][1],
            "scope": "WW",
            "tags": conf["tags"],
            "description": f"{r['latin']}. {r['fact']}" if key == "flowers" else r["fact"],
            "url": r["wikipedia"],
        }
        for i, r in enumerate(arrange(key, rows, days))
    ]
    spec = {k: conf[k] for k in ("title", "blurb", "emoji")}
    spec |= {"tag": "oftheday", "events": events}
    out = ROOT / "seed" / "calendars" / f"{key}.json"
    out.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n")
    print(f"{len(events)} {key} -> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    for name in sys.argv[1:] or SETS:
        build(name)
