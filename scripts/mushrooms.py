"""Generate seed/calendars/mushrooms.json: one mushroom for every day of the year.

The list lives in `seed/mushrooms.jsonl`, one species per line:
    {"name", "latin", "group", "inat", "wikipedia", "pick", "fact"}
`inat` is the iNaturalist taxon id. Only lines with `pick` are used, 366 of them; the others are
spares without a fact. The common name is the title and the description opens with the Latin one.
Each fact comes from the linked English Wikipedia article.

Dates are not seasonal (seasons differ by hemisphere). They are shuffled with a fixed seed, so
re-running gives the same calendar, and two of one genus never follow each other.
Replacing a species in its line keeps every other date.

    python3 scripts/mushrooms.py && ct calendar import seed/calendars/mushrooms.json
"""

from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).parent.parent
SRC = ROOT / "seed" / "mushrooms.jsonl"
OUT = ROOT / "seed" / "calendars" / "mushrooms.json"
SEED = 2027
# Species that belong to a day: latin -> (month, day, sentence added to the fact). The sources for
# the added sentences are in seed/sources.json.
PINNED = {
    "Calocybe gambosa": (4, 23, ""),  # St. George's mushroom, on St. George's Day
    "Psilocybe cyanescens": (
        5,
        13,
        'Life magazine ran the article "Seeking the Magic Mushroom" on this day in 1957.',
    ),
    "Panaeolus cinctulus": (
        6,
        29,
        "On this day in 1955, the Mazatec healer María Sabina let the American writer "
        "R. Gordon Wasson join a mushroom ceremony in Mexico.",
    ),
    "Psilocybe cubensis": (9, 20, "Today is Magic Mushroom Day, first held in 2015."),
    "Psilocybe semilanceata": (
        10,
        3,
        "On this day in 1799, a London family picked some in Green Park by mistake: the first "
        "well-documented case of their effects.",
    ),
}


def arrange(rows: list[dict], days: list[tuple[int, int]]) -> list[dict]:
    """`rows` in the order of `days`: shuffled, pinned ones in place, no genus twice in a row."""
    rows = sorted(rows, key=lambda r: r["inat"])
    rng = random.Random(SEED)
    rng.shuffle(rows)
    fixed = {days.index((month, day)) for month, day, _ in PINNED.values()}
    for latin, (month, day, _) in PINNED.items():
        here = next(i for i, r in enumerate(rows) if r["latin"] == latin)
        there = days.index((month, day))
        rows[here], rows[there] = rows[there], rows[here]

    def genus(i: int) -> str:
        return rows[i % len(rows)]["latin"].split()[0]

    def clash(i: int) -> bool:
        return genus(i) in (genus(i - 1), genus(i + 1))

    free = [i for i in range(len(rows)) if i not in fixed]
    while clashing := [i for i in free if clash(i)]:
        i, j = clashing[0], rng.choice(free)
        rows[i], rows[j] = rows[j], rows[i]
    return rows


def describe(r: dict) -> str:
    note = PINNED.get(r["latin"], (0, 0, ""))[2]
    return f"{r['latin']}. {r['fact']} {note}".strip()


def main() -> None:
    rows = [json.loads(line) for line in SRC.read_text().splitlines()]
    rows = [r for r in rows if r["pick"]]
    start = date(2028, 1, 1)  # a leap year
    days = [(d.month, d.day) for d in (start + timedelta(n) for n in range(366))]
    if len(rows) != len(days):
        raise SystemExit(f"{len(rows)} mushrooms picked, {len(days)} needed")
    events = [
        {
            "name": r["name"],
            "emoji": "🍄",
            "month": month,
            "day": day,
            "scope": "WW",
            "tags": "nature",
            "description": describe(r),
            "url": r["wikipedia"],
        }
        for r, (month, day) in zip(arrange(rows, days), days, strict=True)
    ]
    spec = {
        "title": "Mushrooms",
        "blurb": "The mushroom of the day, all year round, from fly agaric and porcini to "
        "stinkhorns, puffballs and jelly fungi, each with its Latin name and a small "
        "fact. The dates are picked at random, not by season. Not a foraging guide.",
        "emoji": "🍄",
        "tag": "oftheday",
        "events": events,
    }
    OUT.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n")
    print(f"{len(events)} mushrooms -> {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
