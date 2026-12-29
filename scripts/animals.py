"""Generate seed/calendars/animals.json: five animals on every day of the year.

The list lives in `seed/animals.jsonl`, one animal per line:
    {"name", "group", "tier", "extinct", "emoji", "fact"}
`tier` is how well known the animal is (1 household name, 2 known to animal fans,
3 less familiar). `emoji` may be "" when nothing in the Pebble set fits; a fallback
is picked from the name or the group below.

Dates are not tied to the animals. The script spreads them over the 365 days of a
common year (Feb 29 stays empty) so that every day gets about one household name and a
mix of groups, with a fixed seed so re-running gives the same calendar. A few animals
with a well-known awareness day (World Lion Day) are pinned to that day instead.

    python3 scripts/animals.py && ct calendar import seed/calendars/animals.json
"""

from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
SRC = ROOT / "seed" / "animals.jsonl"
OUT = ROOT / "seed" / "calendars" / "animals.json"
PER_DAY = 5
SEED = 2027

# The animal's own awareness day: name -> (month, day, sentence added to the fact).
PINNED = {
    "Plains zebra": (1, 31, "Today is International Zebra Day."),
    "Hippopotamus": (2, 15, "Today is World Hippo Day."),
    "Polar bear": (2, 27, "Today is International Polar Bear Day."),
    "Emperor penguin": (4, 25, "Today is World Penguin Day."),
    "Western honey bee": (5, 20, "Today is World Bee Day."),
    "Green sea turtle": (5, 23, "Today is World Turtle Day."),
    "Giraffe": (6, 21, "Today is World Giraffe Day."),
    "Tiger": (7, 29, "Today is International Tiger Day."),
    "Cat": (8, 8, "Today is International Cat Day."),
    "Lion": (8, 10, "Today is World Lion Day."),
    "African bush elephant": (8, 12, "Today is World Elephant Day."),
    "Asian elephant": (8, 12, "Today is World Elephant Day."),
    "Bornean orangutan": (8, 19, "Today is International Orangutan Day."),
    "Dog": (8, 26, "Today is International Dog Day."),
    "Whale shark": (8, 30, "Today is International Whale Shark Day."),
    "White rhinoceros": (9, 22, "Today is World Rhino Day."),
    "Black rhinoceros": (9, 22, "Today is World Rhino Day."),
    "Western gorilla": (9, 24, "Today is World Gorilla Day."),
    "Common octopus": (10, 8, "Today is World Octopus Day."),
    "Brown-throated sloth": (10, 20, "Today is International Sloth Day."),
    "Snow leopard": (10, 23, "Today is International Snow Leopard Day."),
    "Jaguar": (11, 29, "Today is International Jaguar Day."),
    "Cheetah": (12, 4, "Today is International Cheetah Day."),
}

# Fallback emoji for animals without one of their own: first matching name pattern,
# else the group's default. All are in the Pebble allow-list.
NAME_EMOJI = [
    (r"centipede|millipede|arthropleura|hallucigenia|tardigrad", "🐛"),
    (r"pikaia|caecilian", "🪱"),
    (r"salamander|newt|axolotl|hellbender|olm|mudpuppy|siren|amphiuma", "🦎"),
    (r"slow worm|glass lizard|mole lizard", "🐍"),
    (r"pond skater|water strider|scorpionfly", "🦟"),
    (r"wasp|hornet|yellowjacket", "🐝"),
    (r"termite", "🐜"),
    (r"mantis|stick insect|megastick|leaf insect|walking stick|cicada|katydid|weta|wētā", "🦗"),
    (r"dragonfly|damselfly|darner|meganeura", "🦟"),
    (r"scorpion|vinegaroon", "🦂"),
    (r"coral|anemone|man o' war|blue button|by-the-wind|hydra|jelly", "🪼"),
    (r"horseshoe crab", "🦀"),
    (r"slug|sea hare|spanish dancer|blue dragon|elysia|nudibranch", "🐌"),
    (r"mussel|clam|scallop|cockle|quahog|geoduck|pen shell|shipworm|oyster", "🦪"),
    (r"barnacle|chiton|starfish|sea star|urchin|sea cucumber|brittle star|sand dollar", "🐚"),
    (r"anomalocaris|opabinia|marrella|eurypterid|jaekelopterus|elrathia|paradoxides", "🦐"),
    (r"helicoprion|megalodon", "🦈"),
    (r"argentavis", "🦅"),
    (r"gastornis|phorusrhacos", "🐦"),
    (r"ambulocetus|basilosaurus|livyatan", "🐋"),
    (r"thylacoleo", "🦁"),
    (r"glyptodon|diprotodon|macrauchenia|dickinsonia", "🐾"),
    (r"acanthostega|tiktaalik", "🦎"),
    (r"manatee|dugong", "🦭"),
    (r"lemur|loris|tarsier|bushbaby|galago|aye-aye|sifaka|indri", "🐒"),
    (r"\bray\b|stingray|manta|skate|sawfish|guitarfish", "🐟"),
]
GROUP_EMOJI = {
    "mammal": "🐾",
    "bird": "🐦",
    "reptile": "🦎",
    "amphibian": "🐸",
    "fish": "🐟",
    "insect": "🐛",
    "arachnid": "🕷",
    "crustacean": "🦐",
    "mollusc": "🐚",
    "invertebrate": "🐚",
    "prehistoric": "🦕",
}
TAGS = {"prehistoric": "animals science history"}


def emoji_for(a: dict) -> str:
    if a["emoji"]:
        return a["emoji"]
    for pattern, e in NAME_EMOJI:
        if re.search(pattern, a["name"], re.I):
            return e
    return GROUP_EMOJI[a["group"]]


def days() -> list[tuple[int, int]]:
    lengths = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    return [(m, d) for m, n in enumerate(lengths, 1) for d in range(1, n + 1)]


def assign(animals: list[dict]) -> dict[tuple[int, int], list[dict]]:
    """Pinned animals first, then the rest by tier (household names first), each on the
    least-full day that doesn't have its group yet, ties broken at random."""
    rng = random.Random(SEED)
    cal: dict[tuple[int, int], list[dict]] = {d: [] for d in days()}
    rest = []
    for a in animals:
        if a["name"] in PINNED:
            m, d, _ = PINNED[a["name"]]
            cal[(m, d)].append(a)
        else:
            rest.append(a)
    rng.shuffle(rest)
    rest.sort(key=lambda a: a["tier"])  # stable: random order within each tier
    for a in rest:
        open_days = [d for d, xs in cal.items() if len(xs) < PER_DAY]
        rng.shuffle(open_days)
        day = min(
            open_days,
            key=lambda d: (
                len(cal[d]),
                sum(x["group"] == a["group"] for x in cal[d]),
                sum(x["tier"] == a["tier"] for x in cal[d]),
            ),
        )
        cal[day].append(a)
    return cal


def main() -> None:
    animals = [json.loads(line) for line in SRC.read_text().splitlines() if line.strip()]
    names = [a["name"].lower() for a in animals]
    assert len(set(names)) == len(names), "duplicate names in animals.jsonl"
    assert len(animals) == PER_DAY * len(days()), f"need {PER_DAY * len(days())} animals"
    assert all(n.lower() in names for n in PINNED), "a pinned animal is missing"
    cal = assign(animals)
    events = []
    for (month, day), xs in cal.items():
        assert len(xs) == PER_DAY, (month, day, len(xs))
        for a in sorted(xs, key=lambda a: a["tier"]):
            fact = a["fact"]
            if a["name"] in PINNED:
                fact = f"{fact} {PINNED[a['name']][2]}"
            events.append(
                {
                    "name": a["name"],
                    "emoji": emoji_for(a),
                    "month": month,
                    "day": day,
                    "scope": "WW",
                    "tags": TAGS.get(a["group"], "animals nature"),
                    "description": fact,
                }
            )
    spec = {
        "title": "Animals",
        "blurb": (
            "Five animals for every day of the year, 1,825 in all: mammals, birds, reptiles, "
            "fish, insects, sea creatures and a few prehistoric giants, each with one fact."
        ),
        "emoji": "🐾",
        "tag": "oftheday",
        "events": events,
    }
    OUT.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n")
    print(f"{OUT.relative_to(ROOT)}: {len(events)} events", file=sys.stderr)


if __name__ == "__main__":
    main()
