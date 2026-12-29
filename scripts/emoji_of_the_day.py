"""Generate seed/calendars/emoji-of-the-day.json: every emoji a Pebble can draw, spread
over the year, three or four a day.

    uv run python scripts/emoji_of_the_day.py [--emoji-test emoji-test.txt] [--age DerivedAge.txt]

The set is the firmware allow-list (`celebratetoday/emoji_allowlist.json`, 1,393 codepoints)
minus what `emoji.normalize` refuses or Unicode doesn't call an emoji: the 26 regional
indicators (flags), the 5 skin-tone modifiers and 4 plain text symbols. That leaves 1,358.

A few emoji sit on a day that is theirs (🐝 on World Bee Day, 📅 on World Emoji Day, which
is July 17 because Apple's calendar emoji shows that date). The rest are shuffled with a
fixed seed and interleaved by Unicode group, so a day mixes a face, an animal, an object...
and re-running gives the same file.

Each event is named after the emoji's Unicode name and described with facts from Unicode's
own data files: the code point, when the character joined Unicode (DerivedAge.txt) and
when it became an emoji (the E-version in emoji-test.txt). Both files are downloaded from
unicode.org unless given.
"""

from __future__ import annotations

import json
import random
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWLIST = ROOT / "celebratetoday" / "emoji_allowlist.json"
OUT = ROOT / "seed" / "calendars" / "emoji-of-the-day.json"
EMOJI_TEST_URL = "https://unicode.org/Public/emoji/latest/emoji-test.txt"
AGE_URL = "https://www.unicode.org/Public/UCD/latest/ucd/DerivedAge.txt"
SEED = 1717  # World Emoji Day

UNICODE_YEARS = {
    "1.1": 1993, "2.0": 1996, "2.1": 1998, "3.0": 1999, "3.1": 2001, "3.2": 2002,
    "4.0": 2003, "4.1": 2005, "5.0": 2006, "5.1": 2008, "5.2": 2009, "6.0": 2010,
    "6.1": 2012, "6.2": 2012, "6.3": 2013, "7.0": 2014, "8.0": 2015, "9.0": 2016,
    "10.0": 2017, "11.0": 2018, "12.0": 2019, "12.1": 2019, "13.0": 2020, "14.0": 2021,
    "15.0": 2022, "15.1": 2023, "16.0": 2024, "17.0": 2025,
}  # fmt: skip
# Emoji versions before 11.0 had their own numbers; E0.6 and E0.7 mean "already an
# emoji in Unicode 6.0 / 7.0", before the first Emoji release (1.0, 2015).
EMOJI_YEARS = {
    "0.6": 2010, "0.7": 2014, "1.0": 2015, "2.0": 2015, "3.0": 2016, "4.0": 2016,
    "5.0": 2017, "11.0": 2018, "12.0": 2019, "12.1": 2019, "13.0": 2020, "13.1": 2020,
    "14.0": 2021, "15.0": 2022, "15.1": 2023, "16.0": 2024, "17.0": 2025,
}  # fmt: skip

# Emoji with a day of their own: (char, month, day, why).
ANCHORS = [
    ("🎆", 1, 1, "New Year's Day"),
    ("📻", 2, 13, "World Radio Day"),
    ("❤", 2, 14, "Valentine's Day"),
    ("💘", 2, 14, "Valentine's Day"),
    ("🥧", 3, 14, "Pi Day (3.14)"),
    ("☘", 3, 17, "St Patrick's Day"),
    ("😊", 3, 20, "the International Day of Happiness"),
    ("🌳", 3, 21, "the International Day of Forests"),
    ("💧", 3, 22, "World Water Day"),
    ("🎭", 3, 27, "World Theatre Day"),
    ("🤡", 4, 1, "April Fools' Day"),
    ("🚀", 4, 12, "the International Day of Human Space Flight"),
    ("🌍", 4, 22, "Earth Day"),
    ("📚", 4, 23, "World Book and Copyright Day"),
    ("🐧", 4, 25, "World Penguin Day"),
    ("🎷", 4, 30, "International Jazz Day"),
    ("🐝", 5, 20, "World Bee Day"),
    ("🍵", 5, 21, "International Tea Day"),
    ("🐢", 5, 23, "World Turtle Day"),
    ("🚲", 6, 3, "World Bicycle Day"),
    ("🌊", 6, 8, "World Oceans Day"),
    ("🎵", 6, 21, "World Music Day"),
    ("🧘", 6, 21, "the International Day of Yoga"),
    ("📅", 7, 17, "World Emoji Day, on July 17 as Apple's calendar emoji shows that date"),
    ("♟", 7, 20, "International Chess Day"),
    ("🐅", 7, 29, "International Tiger Day"),
    ("🤝", 7, 30, "the International Day of Friendship"),
    ("🐈", 8, 8, "International Cat Day"),
    ("🐘", 8, 12, "World Elephant Day"),
    ("📷", 8, 19, "World Photography Day"),
    ("🐕", 8, 26, "International Dog Day"),
    ("☮", 9, 21, "the International Day of Peace"),
    ("☕", 10, 1, "International Coffee Day"),
    ("🎃", 10, 31, "Halloween"),
    ("👻", 10, 31, "Halloween"),
    ("🚽", 11, 19, "World Toilet Day"),
    ("📺", 11, 21, "World Television Day"),
    ("⛰", 12, 11, "International Mountain Day"),
    ("🎄", 12, 25, "Christmas"),
    ("🎅", 12, 25, "Christmas"),
    ("🎉", 12, 31, "New Year's Eve"),
]  # fmt: skip

GROUP_TAGS = {
    "Smileys & Emotion": "humor", "People & Body": "people", "Component": "people",
    "Animals & Nature": "animals", "Food & Drink": "food", "Travel & Places": "travel",
    "Activities": "games", "Objects": "home", "Symbols": "language", "Flags": "language",
}  # fmt: skip
SUBGROUP_TAGS = {
    "emotion": "love", "heart": "love", "cat-face": "animals", "monkey-face": "animals",
    "family": "family", "person-sport": "fitness", "person-activity": "fitness",
    "plant-flower": "plants", "plant-other": "plants", "drink": "drink", "food-sweet": "sweets",
    "sky & weather": "weather", "time": "science",
    "transport-ground": "transport", "transport-water": "transport", "transport-air": "transport",
    "event": "culture", "award-medal": "fitness", "sport": "fitness", "game": "games",
    "arts & crafts": "arts", "clothing": "fashion", "sound": "music", "music": "music",
    "musical-instrument": "music", "phone": "tech", "computer": "tech", "light & video": "film",
    "book-paper": "books", "money": "money", "mail": "language", "writing": "books",
    "office": "work", "lock": "safety", "tool": "home", "science": "science",
    "medical": "health", "household": "home", "religion": "faith", "zodiac": "space",
}  # fmt: skip


def lines(path: str | None, url: str) -> list[str]:
    if path:
        return Path(path).read_text(encoding="utf-8").splitlines()
    with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310
        return resp.read().decode("utf-8").splitlines()


def read_emoji(text: list[str]) -> dict[int, dict]:
    """codepoint -> {name, group, subgroup, ev} for single-codepoint emoji."""
    out: dict[int, dict] = {}
    group = subgroup = ""
    for line in text:
        if line.startswith("# group:"):
            group = line.split(":", 1)[1].strip()
        elif line.startswith("# subgroup:"):
            subgroup = line.split(":", 1)[1].strip()
        elif line and not line.startswith("#"):
            seq, rest = line.split(";", 1)
            codes = [int(c, 16) for c in seq.split() if int(c, 16) not in (0xFE0E, 0xFE0F)]
            m = re.search(r"# \S+ E(\d+\.\d+) (.+)$", rest)
            if len(codes) == 1 and m and codes[0] not in out:
                out[codes[0]] = {
                    "name": m.group(2).strip(), "group": group, "subgroup": subgroup,
                    "ev": m.group(1),
                }  # fmt: skip
    return out


def read_ages(text: list[str]) -> list[tuple[int, int, str]]:
    out = []
    for line in text:
        m = re.match(r"([0-9A-F]+)(?:\.\.([0-9A-F]+))?\s*;\s*(\d+\.\d+)", line)
        if m:
            lo = int(m.group(1), 16)
            out.append((lo, int(m.group(2) or m.group(1), 16), m.group(3)))
    return out


def age_of(cp: int, ages: list[tuple[int, int, str]]) -> str:
    return next(v for lo, hi, v in ages if lo <= cp <= hi)


def history(cp: int, age: str, ev: str) -> str:
    ay, ey = UNICODE_YEARS[age], EMOJI_YEARS[ev]
    if ev == "0.6" and age == "6.0":
        return "One of the first emoji, added in Unicode 6.0 (2010)."
    if ev == age or (ev == "0.7" and age == "7.0"):
        return f"Added to Unicode as an emoji in version {age} ({ay})."
    if ev in ("0.6", "0.7"):
        since = f"Unicode {ev[2]}.0 ({ey})"
        return f"In Unicode since version {age} ({ay}), it became an emoji in {since}."
    if ay == ey:
        return f"Added to Unicode in version {age} ({ay}), as part of Emoji {ev}."
    return f"In Unicode since version {age} ({ay}), and an emoji since Emoji {ev} ({ey})."


def tags(info: dict) -> str:
    out = ["language"]
    sub = info["subgroup"]
    tag = SUBGROUP_TAGS.get(sub) or (
        "plants" if sub.startswith("plant") else "animals" if sub.startswith("animal")
        else "travel" if sub.startswith("place") else GROUP_TAGS.get(info["group"])
    )  # fmt: skip
    if tag and tag not in out:
        out.append(tag)
    return " ".join(out)


def days() -> list[tuple[int, int]]:
    lengths = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    return [(m, d) for m, n in enumerate(lengths, 1) for d in range(1, n + 1)]


def event(cp: int, info: dict, age: str, month: int, day: int, why: str = "") -> dict:
    name = info["name"][0].upper() + info["name"][1:]
    desc = f"U+{cp:04X}. {history(cp, age, info['ev'])}"
    if why:
        desc = f"Here for {why}. {desc}"
    return {
        "name": name, "emoji": chr(cp), "month": month, "day": day, "scope": "WW",
        "tags": tags(info), "description": desc,
    }  # fmt: skip


def main(argv: list[str]) -> None:
    arg = lambda flag: argv[argv.index(flag) + 1] if flag in argv else None  # noqa: E731
    info = read_emoji(lines(arg("--emoji-test"), EMOJI_TEST_URL))
    ages = read_ages(lines(arg("--age"), AGE_URL))
    ranges = json.loads(ALLOWLIST.read_text())
    allowed = [cp for a, b in ranges for cp in range(int(a, 16), int(b, 16) + 1)]
    pool = [
        cp for cp in allowed
        if cp in info and not 0x1F1E6 <= cp <= 0x1F1FF and not 0x1F3FB <= cp <= 0x1F3FF
    ]  # fmt: skip
    print(f"{len(allowed)} allowed, {len(pool)} emoji in the calendar")

    calendar = days()
    per_day = {d: [] for d in calendar}
    anchored = set()
    for ch, m, d, why in ANCHORS:
        cp = ord(ch)
        assert cp in pool, f"{ch} is not drawable"
        per_day[(m, d)].append(event(cp, info[cp], age_of(cp, ages), m, d, why))
        anchored.add(cp)

    rest = [cp for cp in pool if cp not in anchored]
    rng = random.Random(SEED)
    rng.shuffle(rest)
    # Interleave by group: each emoji's position within its own group decides its place in
    # the year, so every group is spread evenly and a day rarely gets two of a kind.
    seen: dict[str, int] = {}
    sizes = {g: sum(info[c]["group"] == g for c in rest) for g in {info[c]["group"] for c in rest}}
    keyed = []
    for cp in rest:
        g = info[cp]["group"]
        seen[g] = seen.get(g, 0) + 1
        keyed.append(((seen[g] - 0.5) / sizes[g], rng.random(), cp))
    rest = [cp for *_, cp in sorted(keyed)]

    # Fill: Feb 29 (leap years only) gets 3, the rest share what's left as evenly as possible.
    total = len(pool)
    others = [d for d in calendar if d != (2, 29)]
    base, extra = divmod(total - 3, len(others))
    target = {d: base for d in others} | {(2, 29): 3}
    for d in rng.sample(others, extra):
        target[d] += 1
    over = sum(max(0, len(per_day[d]) - target[d]) for d in calendar)
    assert over == 0, "too many anchors on one day"
    it = iter(rest)
    for m, d in calendar:
        while len(per_day[(m, d)]) < target[(m, d)]:
            cp = next(it)
            per_day[(m, d)].append(event(cp, info[cp], age_of(cp, ages), m, d))
    assert next(it, None) is None

    events = [e for d in calendar for e in per_day[d]]
    spec = {
        "title": "Emoji",
        "was": ["emoji-of-the-day"],
        "blurb": (
            f"The emoji of the day: all {len(events):,} a Pebble watch can draw, three or four a "
            "day across the year, each with its Unicode name and when it became an emoji. "
            "A few sit on a day of their own: 🐝 on World Bee Day, 🎃 on Halloween, "
            "📅 on World Emoji Day."
        ),
        "emoji": "😀",
        "tag": "oftheday",
        "events": events,
    }
    OUT.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(events)} events on {len(calendar)} days")


if __name__ == "__main__":
    main(sys.argv[1:])
