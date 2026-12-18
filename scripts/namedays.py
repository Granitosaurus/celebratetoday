"""Generate seed/calendars/namedays-<cc>.json: one name day calendar per country.

The lists come from small open-source packages (sources and licences in
seed/calendars/NAMEDAYS.md). Unpack them into one folder first; this script only reads
their data files as text, it never runs their code:

    mkdir -p /tmp/namedays && cd /tmp/namedays
    for p in name-day-calendar@1.7.0 namedays-cs@1.2.1 sk-meniny@1.0.0 imieniny@1.0.1 \
             vardadienas@1.0.11 @ellolt/node-red-contrib-vardadieniai@1.2.0 bg-name-days@2.0.0
    do d=$(echo "${p%@*}" | tr '/@' '__')
       mkdir -p "$d" && (cd "$d" && npm pack "$p" && tar xzf *.tgz)
    done
    python -I scripts/namedays.py /tmp/namedays

Each name is its own event. A name that two countries celebrate on the same date is one
event (the library dedupes on name and date), written identically into both files, scoped
to the first of them and naming both in its description.

Every name day returns on the same date each year (`year` null), except Bulgaria's feasts
that move with Orthodox Easter: those are written per year for BG_YEARS.
"""

from __future__ import annotations

import ast
import json
import re
import sys
import unicodedata
from datetime import date, timedelta
from pathlib import Path

NAME_MAX = 80  # services.NAME_MAX
DESCRIPTION_MAX = 300  # services.DESCRIPTION_MAX
EMOJI = "📛"
TAGS = "culture family"
BG_YEARS = range(2027, 2032)

# code: (country, the native word for a name day, adjective, blurb)
COUNTRIES = {
    "LT": ("Lithuania", "Vardadienis", "Lithuanian",
           "Lithuanian name days (vardadieniai): the first names celebrated on each day of the "
           "year, the most common first. A name day is often marked more than a birthday."),
    "LV": ("Latvia", "Vārda diena", "Latvian",
           "Latvian name days (vārda dienas): the names of each day in the Latvian calendar. "
           "Friends drop by with flowers, often unannounced."),
    "PL": ("Poland", "Imieniny", "Polish",
           "Polish name days (imieniny): the patron saints' names for each day of the year, the "
           "common ones first. For many Poles they matter as much as a birthday."),
    "CZ": ("Czechia", "Jmeniny", "Czech",
           "Czech name days (jmeniny, svátek): one or two names for each day of the year from "
           "the traditional Czech calendar."),
    "SK": ("Slovakia", "Meniny", "Slovak",
           "Slovak name days (meniny): the names of each day in the Slovak calendar of names."),
    "HU": ("Hungary", "Névnap", "Hungarian",
           "Hungarian name days (névnap): the main names of each day. In leap years the "
           "names of 24 to 28 February move one day later."),
    "HR": ("Croatia", "Imendan", "Croatian",
           "Croatian name days (imendan): the names celebrated on each day of the year."),
    "EE": ("Estonia", "Nimepäev", "Estonian",
           "Estonian name days (nimepäevad): the first names listed for each day of the year "
           "in the Estonian calendar."),
    "GR": ("Greece", "Ονομαστική εορτή", "Greek",
           "Greek name days (ονομαστικές εορτές) on fixed dates of the Orthodox calendar. "
           "Feasts that move with Easter, such as some years' St George, aren't included yet."),
    "BG": ("Bulgaria", "Имен ден", "Bulgarian",
           "Bulgarian name days (имен ден) on the Orthodox feasts, with the feasts that move "
           "with Easter dated for 2027 to 2031."),
}  # fmt: skip

LEAP_DAYS = {(2, d) for d in range(24, 29)}  # Hungary moves these a day later in leap years

# Source entries that hold more (or less) than one name
FIXES = {
    ("PL", "Piotr. Jagoda"): ["Piotr", "Jagoda"],
    ("PL", "Dominika Rak"): ["Dominika"],
    ("PL", "ulku"): [],  # stray entries, not Polish names
    ("PL", "cenk"): [],
}
SPECIAL = {  # entries that are a day rather than a name: their own description
    "Visu neparasto un kalendāros neierakstīto vārdu diena": (
        "Latvia's name day for everyone whose name isn't in the calendar."
    ),
}


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s).strip()


def add(out: dict, cc: str, month: int, day: int, names) -> None:
    got = out.setdefault(cc, {}).setdefault((int(month), int(day)), [])
    for raw in [names] if isinstance(names, str) else names:
        for n in FIXES.get((cc, nfc(raw)), [nfc(raw)]):
            if n and n not in ("–", "-") and n not in got:
                got.append(n)


def js_literal(text: str):
    """A JS array/object literal of plain data -> Python, without running anything."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    text = re.sub(r"([{,]\s*)([A-Za-z_]\w*)\s*:", r'\1"\2":', text)  # quote keys
    while re.search(r",\s*([,\]}])", text):  # holes and trailing commas
        text = re.sub(r",\s*([,\]}])", r"\1", text)
    text = re.sub(r"\bnull\b", "None", re.sub(r"\btrue\b", "True", text))
    return ast.literal_eval(text)


def name_day_calendar(path: Path) -> dict:
    """name-day-calendar's bundle: data chunks per (country, sex, month). Male names first."""
    s = path.read_text(encoding="utf8")
    chunks = {
        m[1]: m[3]
        for m in re.finditer(
            r"(?:var |,|;)([\w$]+)=[\w$]+\(\([\w$]+,([\w$]+)\)=>\{\2\.exports=(\{.*?\})\}\);", s
        )
    }
    per: dict = {}
    lang = sex = None
    tok = re.compile(
        r'e\.lang==="(\w\w)"|e\.sex==="(\w+)"|e\.month===(\d+)\)return Promise\.resolve\(\)'
        r"\.then\(\(\)=>[\w$]+\(([\w$]+)\(\)\)\)"
    )
    for m in tok.finditer(s):
        if m[1]:
            lang, sex = m[1], None
        elif m[2]:
            sex = m[2]
        else:
            body = re.sub(r"\\x([0-9A-Fa-f]{2})", r"\\u00\1", chunks[m[4]])
            for k, names in json.loads(body).items():
                mm, dd = (int(x) for x in k.split("-"))
                per.setdefault(lang, {}).setdefault((mm, dd), {}).setdefault(sex, []).extend(names)
    out: dict = {}
    for lang, days in per.items():
        for (mm, dd), by_sex in days.items():
            add(out, lang, mm, dd, by_sex.get("male", []) + by_sex.get("female", []))
    return out


def orthodox_easter(year: int) -> date:
    a, b, c = year % 19, year % 4, year % 7
    d = (19 * a + 15) % 30
    e = (2 * b + 4 * c + 6 * d + 6) % 7
    return date(year, 3, 22) + timedelta(days=d + e + 13)  # Julian -> Gregorian, 1900-2099


def bulgaria(src: Path) -> tuple[dict, dict]:
    """Fixed feasts -> {(m, d): [(feast, names)]}, moveable -> {(y, m, d): [(feast, names)]}."""
    fixed: dict = {}
    for f in sorted((src / "data").glob("*.js")):
        s = f.read_text(encoding="utf8")
        m = re.search(r"export const \w+ = (\[.*\]);", s, re.S)
        if not m or f.stem in ("nameDays", "transliteration-map"):
            continue
        for e in js_literal(m[1]):
            if e.get("moveable"):
                continue
            fixed.setdefault((e["month"], e["day"]), []).append(
                (e["holidayLatin"], [e["name"], *e["variants"]])
            )
    s = (src / "moveable.js").read_text(encoding="utf8")
    feasts = js_literal(re.search(r"export const moveableHolidays = (\[.*\]);", s, re.S)[1])
    moving: dict = {}
    for year in BG_YEARS:
        easter = orthodox_easter(year)
        for h in feasts:
            d = easter + timedelta(days=h["offsetFromEaster"])
            names = [n for e in h["entries"] for n in (e["name"], *e["variants"])]
            moving.setdefault((year, d.month, d.day), []).append((h["holidayLatin"], names))
    return fixed, moving


def load(root: Path) -> tuple[dict, dict, dict]:
    ndc = name_day_calendar(root / "name-day-calendar/package/dist/index.mjs")
    out: dict = {}
    # Czech, Lithuanian, Latvian: {"MM-DD": name | [names]}
    for cc, f in (
        ("CZ", "namedays-cs/package/dist/names.json"),
        ("LT", "_ellolt_node-red-contrib-vardadieniai/package/vardadieniai.json"),
        ("LV", "vardadienas/package/data/namedays.json"),
    ):
        for k, v in json.loads((root / f).read_text(encoding="utf8")).items():
            add(out, cc, *k.split("-"), v)
    # Polish: months of days of names
    s = (root / "imieniny/package/lib/imiona.js").read_text(encoding="utf8")
    for mi, month in enumerate(js_literal(s[s.index("[") : s.rindex("]") + 1])):
        for di, names in enumerate(month):
            add(out, "PL", mi + 1, di + 1, names)
    # Slovak: {names:[...],day:D,month:M}
    s = (root / "sk-meniny/package/index.js").read_text(encoding="utf8")
    for names, d, m in re.findall(r"\{names:\[([^\]]*)\],day:(\d+),month:(\d+)\}", s):
        add(out, "SK", m, d, re.findall(r'"([^"]*)"', names))
    # The rest straight from name-day-calendar (its Hungarian list is the main names only)
    for cc in ("HU", "HR", "EE", "GR"):
        out[cc] = ndc[cc]
    # Polish lists are long and alphabetical: put the names name-day-calendar also has first:
    # those are the ones people expect to see.
    for cc in ("PL",):
        for k, names in out[cc].items():
            common = set(ndc.get(cc, {}).get(k, []))
            names.sort(key=lambda n: n not in common)  # stable: source order otherwise
    fixed, moving = bulgaria(root / "bg-name-days/package/src")
    return out, fixed, moving


def and_list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def event(name: str, ccs: list[str], m: int, d: int, feasts=(), year=None) -> dict:
    if name in SPECIAL:
        desc = SPECIAL[name]
    elif len(ccs) == 1:
        desc = f"{COUNTRIES[ccs[0]][2]} name day ({COUNTRIES[ccs[0]][1].lower()})"
        if feasts:
            desc += " on " + " and ".join(feasts)
        desc += "."
        if ccs == ["HU"] and (m, d) in LEAP_DAYS:
            desc += " In leap years it is a day later."
    else:
        desc = "Name day in " + and_list([COUNTRIES[c][0] for c in ccs]) + "."
        if "HU" in ccs and (m, d) in LEAP_DAYS:
            desc += " In leap years Hungary marks it a day later."
    e = {
        "name": name,
        "emoji": EMOJI,
        "month": m,
        "day": d,
        **({"year": year} if year else {}),
        "scope": ccs[0],
        "tags": TAGS,
        "description": desc,
    }
    assert len(e["name"]) <= NAME_MAX and len(e["description"]) <= DESCRIPTION_MAX, e
    return e


def collect(root: Path) -> dict:
    """{(lower name, month, day, year): {"name", "ccs", "feasts"}} in country and date order:
    the library's dedupe key, so a name two countries share on a date is one entry."""
    out, bg_fixed, bg_moving = load(root)
    rows = []  # (cc, year, month, day, name, feasts)
    for cc in COUNTRIES:
        if cc == "BG":
            for (m, d), feasts in bg_fixed.items():
                rows += [("BG", None, m, d, nfc(n), f) for f, ns in feasts for n in ns]
            for (y, m, d), feasts in bg_moving.items():
                rows += [("BG", y, m, d, nfc(n), f) for f, ns in feasts for n in ns]
        else:
            rows += [(cc, None, m, d, n, None) for (m, d), ns in out[cc].items() for n in ns]
    entries: dict = {}
    for cc, y, m, d, name, feast in rows:
        new = {"name": name, "ccs": [], "feasts": []}
        e = entries.setdefault((name.lower(), int(m), int(d), y), new)
        if cc not in e["ccs"]:
            e["ccs"].append(cc)
        if feast and feast not in e["feasts"]:
            e["feasts"].append(feast)
    return entries


def main(root: Path, dest: Path) -> None:
    entries = collect(root)
    for cc, (country, _, _, blurb) in COUNTRIES.items():
        events = [
            event(e["name"], e["ccs"], m, d, e["feasts"], y)
            for (_, m, d, y), e in sorted(
                entries.items(), key=lambda kv: (kv[0][3] or 0, kv[0][1], kv[0][2])
            )
            if cc in e["ccs"]
        ]
        spec = {"title": f"Name Days: {country}", "blurb": blurb, "emoji": EMOJI, "events": events}
        path = dest / f"namedays-{cc.lower()}.json"
        path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf8")
        print(f"{path}: {len(events)} events")
    shared = sum(len(e["ccs"]) > 1 for e in entries.values())
    print(f"{len(entries)} events in all, {shared} shared by two or more countries")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(__file__).resolve().parent.parent / "seed/calendars")
