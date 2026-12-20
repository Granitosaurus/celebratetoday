"""Write seed/translations/holidays.json: local names for the public holiday events in
seed/calendars/holidays-*.json, loaded with `ct translations import`.

Source: python-holidays. For each event we look up the date in the country's own holiday list,
in every language python-holidays has for that country that is one of ours, and match the
English name to ours. Shared events (Christmas, Easter...) also get names from the home
country of each tier-2 language (DE for German, ES for Spanish...), matched the same way.

Priority when two countries give a name in the same language: the language's home country,
then the most common text.

    uvx --with holidays --from python python scripts/holiday_names.py

Prints a report (unmatched and low-confidence matches, picks between conflicting names).
Re-run after adding holiday calendars or upgrading python-holidays, then import again.
"""

from __future__ import annotations

import collections
import datetime as dt
import difflib
import glob
import json
import re
import sys
from pathlib import Path

import holidays

ROOT = Path(__file__).parent.parent

LANGS = "lt lv et pl cs sk hu hr bg el sv fi es pt de fr it ja zh-Hans ko id th".split()
HOME = {
    "lt": "LT", "lv": "LV", "et": "EE", "pl": "PL", "cs": "CZ", "sk": "SK", "hu": "HU",
    "hr": "HR", "bg": "BG", "el": "GR", "sv": "SE", "fi": "FI", "es": "ES", "pt": "PT",
    "de": "DE", "fr": "FR", "it": "IT", "ja": "JP", "zh-Hans": "CN", "ko": "KR",
    "id": "ID", "th": "TH",
}  # fmt: skip
# python-holidays language code -> ours
PH2US = {"sv_FI": "sv", "zh_CN": "zh-Hans", "pt_PT": "pt", "pt_BR": None, "zh_TW": None}
CATS = {"SE": ("public", "de_facto"), "SK": ("public", "workday")}
# Our English name -> words that python-holidays' English name may use instead.
ALIASES = {
    "May Day": ["labor day", "labour day", "may day"],
    "Second Day of Christmas": ["second day of christmas", "boxing day", "st. stephen",
                                "26 december", "christmas day (second"],
    "Easter": ["easter sunday", "easter"],
    "Pentecost Sunday": ["whit sunday", "pentecost", "whitsun"],
    "All Saints' Day": ["all saints"],
    "Epiphany": ["epiphany", "three kings"],
    "Whit Monday": ["whit monday", "pentecost monday"],
    # Checked by hand against python-holidays' English names (2026-12-19).
    "Bulgarian Alphabet Day": ["day of slavonic alphabet"],
    "Assumption Day": ["assumption", "dormition of the mother of god"],
    "Orthodox Whit Monday": ["pentecost monday", "whit monday"],
    "Vukovar Massacre Memorial Day": ["remembrance day"],
    "Lithuanian State Restoration Day": ["restoration of the state of lithuania"],
    "Lithuanian Independence Restoration Day": ["restoration of independence of lithuania"],
    "Joninės (Midsummer Day)": ["day of dew and saint john"],
    "Līgo Day": ["midsummer eve"],
    "Polish Constitution Day": ["third of may"],
    "Slovak Republic Day": ["establishment of the slovak republic"],
    "V-E Day": ["victory over fascism", "victory day"],
    "Czechoslovak Independence Day": ["czech-slovak state", "czechoslovak state"],
}  # fmt: skip
ALIASES["May Day"] += ["international workers' day"]
ALIASES["Second Day of Christmas"] += ["saint stephen's day"]
ALIASES["May Day"] += ["national day"]  # Poland: Swieto Panstwowe
# (country, our name): python-holidays has a name that day, but it isn't this event's name.
SKIP = {
    ("BG", "Second Day of Christmas"),  # BG names 25 and 26 Dec both "Christmas"
    ("BG", "Orthodox Easter Monday"),  # BG names Sunday and Monday both "Easter"
    ("GR", "Second Day of Christmas"),  # GR's 26 Dec name is the Synaxis of the Theotokos
    ("HU", "Hungarian Revolution Day"),  # HU names 15 Mar and 23 Oct both "National Day"
    ("HU", "Hungarian 1956 Revolution Day"),
    ("SK", "New Year's Day"),  # SK lists only Republic Day on 1 Jan
}


def ph_lang(code: str) -> str | None:
    if code in PH2US:
        return PH2US[code]
    base = code.split("_")[0]
    return base if base in LANGS and base not in ("zh", "pt") else None


def names_on(cc: str, year: int, lang: str) -> dict[dt.date, list[str]]:
    h = holidays.country_holidays(
        cc, years=year, language=lang, categories=CATS.get(cc, ("public",))
    )
    out = {}
    for d in h:
        out[d] = [n for n in h.get_list(d)]
    return out


def score(ours: str, theirs_en: str) -> float:
    a, b = ours.lower(), theirs_en.lower()
    if "observed" in b:
        return 0.0
    for alias in ALIASES.get(ours, []):
        if alias in b:
            return 1.0
    if "observed" in b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def match(ours_names: list[str], en_names: list[str], floor: float) -> dict[str, int]:
    """Assign each of our names on a date to an index in python-holidays' list."""
    pairs = sorted(
        ((score(o, e), o, i) for o in ours_names for i, e in enumerate(en_names)), reverse=True
    )
    used_o, used_i, out = set(), set(), {}
    for s, o, i in pairs:
        if o in used_o or i in used_i or s < floor:
            continue
        out[o] = i
        used_o.add(o)
        used_i.add(i)
    return out


def main(outfile: str = str(ROOT / "seed" / "translations" / "holidays.json")) -> None:
    root = ROOT
    events = {}  # key -> event
    by_country = collections.defaultdict(list)
    for f in sorted(glob.glob(str(root / "seed/calendars/holidays-*.json"))):
        cc = Path(f).stem.split("-")[1].upper()
        for e in json.loads(Path(f).read_text())["events"]:
            key = (e["name"], e["month"], e["day"], e["year"], e["scope"])
            events[key] = e
            by_country[cc].append(key)

    # candidates[key][lang] -> list of (text, cc, ph_lang)
    cand = collections.defaultdict(lambda: collections.defaultdict(list))
    report = {"unmatched": [], "skipped": [], "low_score": []}

    def collect(cc: str, keys: list[tuple], floor: float = 0.55) -> None:
        cls = holidays.country_holidays(cc)
        langs = [c for c in cls.supported_languages if ph_lang(c)]
        if (
            cls.default_language
            and ph_lang(cls.default_language)
            and cls.default_language not in langs
        ):
            langs.append(cls.default_language)
        by_date = collections.defaultdict(list)
        for k in keys:
            y = k[3] or 2027
            by_date[dt.date(y, k[1], k[2])].append(k)
        years = sorted({d.year for d in by_date})
        en = {}
        loc = collections.defaultdict(dict)
        for y in years:
            en.update(names_on(cc, y, "en_US"))
            for code in langs:
                loc[code].update(names_on(cc, y, code))
        for d, ks in by_date.items():
            if d not in en:
                for k in ks:
                    report["unmatched"].append([cc, k[0], str(d), "no holiday that day"])
                continue
            m = match([k[0] for k in ks if (cc, k[0]) not in SKIP], en[d], floor)
            for k in ks:
                if (cc, k[0]) in SKIP:
                    report["skipped"].append([cc, k[0], str(d), en[d]])
                    continue
                if k[0] not in m:
                    report["unmatched"].append([cc, k[0], str(d), en[d]])
                    continue
                i = m[k[0]]
                s = score(k[0], en[d][i])
                if s < 0.8:
                    report["low_score"].append([cc, k[0], en[d][i], round(s, 2)])
                for code in langs:
                    texts = loc[code].get(d)
                    if texts and len(texts) == len(en[d]):
                        cand[k][ph_lang(code)].append((texts[i], cc, code))

    for cc, keys in by_country.items():
        collect(cc, keys)
    # Tier-2 home countries: only shared (WW) events.
    shared = [k for k in events if k[4] == "WW"]
    for lang in LANGS[12:]:
        cc = HOME[lang]
        before = len(report["unmatched"])
        collect(cc, shared, floor=0.8)
        del report["unmatched"][before:]  # a WW event not off in DE/JP... is expected

    rows, conflicts = [], []
    for k, per_lang in cand.items():
        for lang, opts in per_lang.items():
            home = [o for o in opts if o[1] == HOME[lang] and ph_lang(o[2]) == lang]
            pick = home or opts
            text = collections.Counter(o[0] for o in pick).most_common(1)[0][0]
            texts = {o[0] for o in opts}
            if len(texts) > 1:
                conflicts.append([k[0], lang, text, sorted(texts - {text})])
            rows.append({
                "name": k[0], "month": k[1], "day": k[2], "year": k[3], "field": "name",
                "lang": lang, "text": re.sub(r"\s+", " ", text).strip(),
                "origin": f"python-holidays:{holidays.__version__}",
            })  # fmt: skip
    rows.sort(key=lambda r: (r["month"], r["day"], r["year"] or 0, r["name"], r["lang"]))
    out = Path(outfile)
    out.parent.mkdir(parents=True, exist_ok=True)
    body = ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
    out.write_text("[\n" + body + "\n]\n")
    report["conflicts"] = conflicts
    report["low_score"] = sorted({tuple(x) for x in report["low_score"]})
    named = {(r["name"], r["month"], r["day"], r["year"]) for r in rows}
    print(f"wrote {len(rows)} names for {len(named)} of {len(events)} events to {out}")
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:2])
