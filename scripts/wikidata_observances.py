"""Observances from Wikidata: fetch, review in chunks, merge, build the seed files.

Wikidata has ~3,700 holidays, observances, world days and awareness days with a fixed day in
the year (P837). They fill International Days and the country calendars. The data needs a
review before it goes in: "no country" often isn't worldwide (Russia Day), religious and
ancient festivals aren't always marked, movable days carry odd dates, and nothing has our
emoji, tags or descriptions. So:

    uv run python scripts/wikidata_observances.py fetch            # -> seed/wikidata/raw.json
    uv run python scripts/wikidata_observances.py chunks todo/     # review chunks, 100 rows each
    # reviewers (Claude Code subagents) fill the rows, following seed/wikidata/GUIDE.md
    uv run python scripts/wikidata_observances.py check todo/      # validate the answers
    uv run python scripts/wikidata_observances.py merge todo/      # -> decisions.jsonl
    uv run python scripts/wikidata_observances.py review-data out.json  # for the review page
    uv run python scripts/wikidata_observances.py apply-review answers.json  # the owner's calls
    uv run python scripts/wikidata_observances.py build            # -> the seed files
    uv run ct wikidata import seed/wikidata/observances.json && uv run ct curate
    uv run ct translations import seed/translations/wikidata.json

`decisions.jsonl` (one reviewed row per Wikidata item) is the source of truth: re-fetching
keeps the decisions of items already reviewed, and only new items need a review.
"""

from __future__ import annotations

import calendar
import datetime as dates
import functools
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
DIR = ROOT / "seed" / "wikidata"
RAW = DIR / "raw.json"
DECISIONS = DIR / "decisions.jsonl"
OUT = DIR / "observances.json"
TRANSLATIONS = ROOT / "seed" / "translations" / "wikidata.json"
UA = "celebratetoday-dataset-builder/0.1 (https://celebratetoday.app)"
SPARQL = "https://query.wikidata.org/sparql"
API = "https://www.wikidata.org/w/api.php"
CHUNK = 100

# holiday, observance, world day, awareness day, public holiday
CLASSES = "wd:Q1445650 wd:Q16675435 wd:Q2558684 wd:Q422695 wd:Q1197685"
RELIGIOUS_HOLIDAY = "Q375011"
PUBLIC_HOLIDAY = "Q1197685"
FIELDS = ("decision", "reason", "scope", "holiday", "month", "day", "name", "emoji", "tags",
          "description", "duplicate_of", "note")  # fmt: skip
DECISIONS_OK = {"keep", "drop", "unclear"}
REASONS = {"religious", "military", "political", "ancient", "defunct", "movable", "duplicate",
           "dud", "sad", "other"}  # fmt: skip


# ------------------------------------------------------------------ fetch


def _get(url: str, params: dict) -> dict:
    req = urllib.request.Request(
        url + "?" + urllib.parse.urlencode(params),
        headers={"User-Agent": UA, "Accept": "application/sparql-results+json"},
    )
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.load(r)
        except Exception as exc:  # noqa: BLE001 - network: retry, then give up loudly
            print(f"  retry {attempt + 1}: {exc}", file=sys.stderr)
            time.sleep(5 * (attempt + 1))
    raise SystemExit(f"giving up on {url}")


def _sparql(query: str) -> list[dict]:
    return _get(SPARQL, {"query": query, "format": "json"})["results"]["bindings"]


def _qid(uri: str) -> str:
    return uri.rsplit("/", 1)[1]


def _month_day(label: str) -> tuple[int, int] | None:
    months = {m: i for i, m in enumerate(calendar.month_name) if m}
    m = re.fullmatch(r"(\d{1,2}) (\w+)|(\w+) (\d{1,2})", label or "")
    if not m:
        return None
    d, mo = (m[1], m[2]) if m[1] else (m[4], m[3])
    return (months[mo], int(d)) if mo in months else None


def fetch() -> None:
    """Every item that is a holiday/observance/world day/awareness day with a P837 day.
    The SPARQL service times out on joins over this set, so it gives the item list and the
    small lookups, and the entities come from the API, 50 at a time."""
    items_q = (
        "SELECT DISTINCT ?item ?d WHERE { VALUES ?cls { " + CLASSES + " }"
        " ?item wdt:P31/wdt:P279* ?cls . ?item wdt:P837 ?d . }"
    )
    pairs = _sparql(items_q)
    items = sorted({_qid(b["item"]["value"]) for b in pairs})
    print(f"{len(items)} items")
    day_ids = sorted({_qid(b["d"]["value"]) for b in pairs})
    days = {}
    for i in range(0, len(day_ids), 200):
        vals = " ".join(f"wd:{d}" for d in day_ids[i : i + 200])
        q = "SELECT ?d ?l WHERE { VALUES ?d { %s } ?d rdfs:label ?l FILTER(LANG(?l)='en') }"
        for b in _sparql(q % vals):
            days[_qid(b["d"]["value"])] = _month_day(b["l"]["value"])
    iso = {
        _qid(b["c"]["value"]): b["iso"]["value"]
        for b in _sparql("SELECT ?c ?iso WHERE { ?c wdt:P297 ?iso }")
    }
    subclasses = "SELECT DISTINCT ?c WHERE { ?c wdt:P279* wd:%s }"
    rel = {_qid(b["c"]["value"]) for b in _sparql(subclasses % RELIGIOUS_HOLIDAY)}
    pub = {_qid(b["c"]["value"]) for b in _sparql(subclasses % PUBLIC_HOLIDAY)}
    ents: dict[str, dict] = {}
    for i in range(0, len(items), 50):
        ents.update(_get(API, {
            "action": "wbgetentities", "ids": "|".join(items[i : i + 50]), "format": "json",
            "props": "labels|descriptions|claims|sitelinks", "languages": "en|lt|th",
        })["entities"])  # fmt: skip
        time.sleep(0.3)
    rows = []
    for q, e in sorted(ents.items()):
        claims = e.get("claims", {})

        def ids(p: str, claims=claims) -> list[str]:
            return [
                v["id"]
                for c in claims.get(p, [])
                if isinstance(v := c["mainsnak"].get("datavalue", {}).get("value"), dict)
                and "id" in v
            ]

        dates = sorted({days[d] for d in ids("P837") if days.get(d)})
        if not dates:
            continue
        p31 = ids("P31")
        label = lambda lang, e=e: e.get("labels", {}).get(lang, {}).get("value", "")  # noqa: E731
        rows.append({
            "qid": q, "en": label("en"), "lt": label("lt"), "th": label("th"),
            "wd_description": e.get("descriptions", {}).get("en", {}).get("value", ""),
            "dates": [list(d) for d in dates],
            "countries": sorted({iso[c] for c in ids("P17") if c in iso}),
            "wd_religious": bool(set(p31) & rel or claims.get("P140")),
            "wd_public_holiday": bool(set(p31) & pub),
            "sitelinks": len(e.get("sitelinks", {})),
            "enwiki": e.get("sitelinks", {}).get("enwiki", {}).get("title", ""),
        })  # fmt: skip
    DIR.mkdir(parents=True, exist_ok=True)
    RAW.write_text(json.dumps(rows, ensure_ascii=False, indent=0) + "\n")
    print(f"wrote {len(rows)} items with a day to {RAW.relative_to(ROOT)}")


# ------------------------------------------------------------------ review chunks


@functools.cache
def _library_by_day() -> dict[str, list[str]]:
    """mm-dd -> names of the library and curated-set events that day (for duplicates)."""
    out: dict[str, set[str]] = {}
    events = json.loads((ROOT / "seed" / "events.json").read_text())
    for f in sorted((ROOT / "seed" / "calendars").glob("holidays-*.json")):
        events += json.loads(f.read_text())["events"]
    for e in events:
        out.setdefault(f"{e['month']:02d}-{e['day']:02d}", set()).add(e["name"])
    return {k: sorted(v) for k, v in out.items()}


def _decided() -> dict[str, dict]:
    if not DECISIONS.exists():
        return {}
    return {r["qid"]: r for r in map(json.loads, DECISIONS.read_text().splitlines()) if r}


def chunks(todo: Path) -> None:
    """Write the not-yet-decided items as JSONL chunks for reviewers, with the library's
    events on the same days so duplicates can be spotted. Popular items first."""
    raw = json.loads(RAW.read_text())
    done = _decided()
    lib = _library_by_day()
    rows = [r for r in raw if r["qid"] not in done]
    rows.sort(key=lambda r: -r["sitelinks"])
    todo.mkdir(parents=True, exist_ok=True)
    for i in range(0, len(rows), CHUNK):
        with (todo / f"wd-{i // CHUNK + 1:03d}.jsonl").open("w") as f:
            for r in rows[i : i + CHUNK]:
                same = {f"{m:02d}-{d:02d}": lib.get(f"{m:02d}-{d:02d}", []) for m, d in r["dates"]}
                row = {k: r[k] for k in ("qid", "en", "wd_description", "dates", "countries",
                                         "wd_religious", "wd_public_holiday", "sitelinks",
                                         "enwiki")}  # fmt: skip
                row["library_same_day"] = same
                row.update(dict.fromkeys(FIELDS, ""))
                row["holiday"] = row["month"] = row["day"] = None
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{len(rows)} items to review in {(len(rows) + CHUNK - 1) // CHUNK} chunks in {todo}")


def _problems(r: dict) -> list[str]:
    from celebratetoday import emoji, services

    p = []
    dec = r.get("decision")
    if dec not in DECISIONS_OK:
        return [f"decision must be one of {sorted(DECISIONS_OK)}"]
    if dec == "drop":
        if r.get("reason") not in REASONS:
            p.append(f"reason must be one of {sorted(REASONS)}")
        if r.get("reason") == "duplicate" and not r.get("duplicate_of"):
            p.append("duplicate needs duplicate_of (the library event's exact name)")
        return p
    if dec == "unclear" and not r.get("note"):
        p.append("unclear needs a note saying what the owner should decide")
    scope = r.get("scope")
    if scope != "WW" and scope not in services.COUNTRIES:
        p.append("scope must be WW or a country code")
    if not isinstance(r.get("holiday"), bool):
        p.append("holiday must be true or false")
    try:
        dates.date(2028, int(r.get("month")), int(r.get("day")))  # 2028: Feb 29 is fine
    except (TypeError, ValueError):
        p.append("month/day must be a real date")
    if not (r.get("name") or "").strip() or len(r["name"]) > services.NAME_MAX:
        p.append(f"name required, at most {services.NAME_MAX} characters")
    if not emoji.normalize(r.get("emoji") or ""):
        p.append("emoji missing or not in the Pebble allow-list")
    tags = (r.get("tags") or "").split()
    if not tags or any(t not in services.TAGS for t in tags) or len(tags) > services.MAX_TAGS:
        p.append("tags: 1-6 from the vocabulary in GUIDE.md")
    if not 40 <= len(r.get("description") or "") <= services.DESCRIPTION_MAX:
        p.append(f"description 40-{services.DESCRIPTION_MAX} characters")
    return p


def check(todo: Path) -> int:
    bad = 0
    for f in [todo] if todo.is_file() else sorted(todo.glob("wd-*.jsonl")):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            r = json.loads(line)
            if not r.get("decision"):
                continue  # not answered yet
            for msg in _problems(r):
                bad += 1
                print(f"{f.name}:{n} {r['qid']} {r['en']!r}: {msg}")
    print("ok" if not bad else f"{bad} problems")
    return 1 if bad else 0


def merge(todo: Path) -> None:
    """Add the answered, valid rows to decisions.jsonl (a later answer replaces an earlier)."""
    done = _decided()
    added = skipped = 0
    for f in sorted(todo.glob("wd-*.jsonl")):
        for line in f.read_text().splitlines():
            r = json.loads(line)
            if not r.get("decision") or _problems(r):
                skipped += 1
                continue
            done[r["qid"]] = {k: r[k] for k in ("qid", "en", *FIELDS)} | {"by": "claude-code"}
            added += 1
    _write_decisions(done)
    print(f"merged {added}, skipped {skipped} (unanswered or invalid); {len(done)} decided")


def _write_decisions(done: dict[str, dict]) -> None:
    DECISIONS.write_text(
        "".join(json.dumps(done[q], ensure_ascii=False) + "\n" for q in sorted(done))
    )


# ------------------------------------------------------------------ owner review


def review_data(out: Path, drops: int = 60) -> None:
    """The rows the owner looks at: every `unclear` one, plus a sample of drops and keeps to
    check the reviewers' judgement. Joined with the raw Wikidata facts."""
    import random

    raw = {r["qid"]: r for r in json.loads(RAW.read_text())}
    done = _decided()
    rng = random.Random(7)
    unclear = [r for r in done.values() if r["decision"] == "unclear" and not r.get("owner")]
    dropped = [r for r in done.values() if r["decision"] == "drop" and not r.get("owner")]
    kept = [r for r in done.values() if r["decision"] == "keep" and not r.get("owner")]
    # every kept military/political holiday: the policy allows them, the owner checks each
    touchy = [r for r in kept if {"military", "politics"} & set(r["tags"].split())]
    kept = [r for r in kept if r not in touchy]
    pick = (
        [("unclear", r) for r in unclear]
        + [("military or political", r) for r in touchy]
        + [("drop sample", r) for r in rng.sample(dropped, min(drops, len(dropped)))]
        + [("keep sample", r) for r in rng.sample(kept, min(drops, len(kept)))]
    )
    rows = [
        {"group": g, **r, "wd": {k: raw[r["qid"]][k] for k in
                                 ("wd_description", "dates", "countries", "sitelinks", "enwiki")}}
        for g, r in pick
    ]  # fmt: skip
    out.write_text(json.dumps(rows, ensure_ascii=False))
    print(f"{len(unclear)} unclear + samples -> {out} ({len(rows)} rows)")


def apply_review(answers: Path) -> None:
    """The owner's calls: [{qid, decision: keep|drop, note?}]. They override the reviewers'
    and are marked `owner: true`, so they are never asked again."""
    done = _decided()
    n = 0
    for a in json.loads(answers.read_text()):
        r = done.get(a["qid"])
        if not r or a.get("decision") not in ("keep", "drop"):
            continue
        r["decision"] = a["decision"]
        if a["decision"] == "drop" and r.get("reason") not in REASONS:
            r["reason"] = "other"
        if a.get("note"):
            r["owner_note"] = a["note"]
        r["owner"] = True
        n += 1
    _write_decisions(done)
    print(f"applied {n} owner decisions")


# ------------------------------------------------------------------ build


def _library_date(name: str, dates: list) -> tuple[int, int]:
    """The date of the library event a duplicate names: the Wikidata date it shares, else the
    first Wikidata date."""
    lib = _library_by_day()
    for m, d in dates:
        if name in lib.get(f"{m:02d}-{d:02d}", []):
            return m, d
    return tuple(dates[0])


def _url(qid: str, enwiki: str) -> str:
    if enwiki:
        return "https://en.wikipedia.org/wiki/" + urllib.parse.quote(enwiki.replace(" ", "_"))
    return f"https://www.wikidata.org/wiki/{qid}"


def build() -> None:
    """observances.json: the kept rows as library events (seed shape plus qid and
    popularity), and the Lithuanian/Thai labels as trusted translations. Duplicates of library
    events pass their popularity and labels on to the library event."""
    raw = {r["qid"]: r for r in json.loads(RAW.read_text())}
    events, translations, boosts = [], [], []
    for r in _decided().values():
        w = raw.get(r["qid"])
        if not w:
            continue
        if r["decision"] == "keep":
            name, month, day = r["name"].strip(), int(r["month"]), int(r["day"])
            tags = r["tags"].split()
            if r["holiday"] and "holiday" not in tags:
                tags = ["holiday", *tags]
            events.append({
                "qid": r["qid"], "name": name, "emoji": r["emoji"], "month": month, "day": day,
                "year": None, "scope": r["scope"], "tags": " ".join(tags[:6]),
                "description": r["description"].strip(),
                "url": _url(r["qid"], w["enwiki"]),
                "popularity": w["sitelinks"],
            })  # fmt: skip
        elif r["decision"] == "drop" and r.get("reason") == "duplicate" and r.get("duplicate_of"):
            name = r["duplicate_of"]
            month, day = _library_date(name, w["dates"])
            boosts.append({"qid": r["qid"], "name": name, "month": month, "day": day,
                           "popularity": w["sitelinks"]})  # fmt: skip
        else:
            continue
        for lang in ("lt", "th"):
            if w.get(lang):
                translations.append({"name": name, "month": month, "day": day, "year": None,
                                     "field": "name", "lang": lang, "text": w[lang],
                                     "origin": f"wikidata:{r['qid']}"})  # fmt: skip
    events.sort(key=lambda e: (e["month"], e["day"], e["name"]))
    OUT.write_text(json.dumps({"events": events, "duplicates": boosts}, ensure_ascii=False,
                              indent=1) + "\n")  # fmt: skip
    TRANSLATIONS.write_text(json.dumps(translations, ensure_ascii=False, indent=1) + "\n")
    print(f"{len(events)} events, {len(boosts)} duplicates, {len(translations)} translations")


def main(argv: list[str]) -> int:
    cmd, *args = argv or ["help"]
    if cmd == "fetch":
        fetch()
    elif cmd == "chunks":
        chunks(Path(args[0]))
    elif cmd == "check":
        return check(Path(args[0]))
    elif cmd == "merge":
        merge(Path(args[0]))
    elif cmd == "review-data":
        review_data(Path(args[0]))
    elif cmd == "apply-review":
        apply_review(Path(args[0]))
    elif cmd == "build":
        build()
    else:
        print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
