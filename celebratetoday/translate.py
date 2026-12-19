"""Batch machine translation of the site's own content (phase 3 of the i18n roadmap).

What gets translated: the text of the site library and its curated sets, i.e. public events
owned by nobody (`owner_id IS NULL`) and the title/blurb of the site's calendars. A field
needs a translation in a language when it has no approved row there and its machine row is
missing or was written for an older source text (`source_hash` differs). Approved and
proposed rows are never touched: this module only ever writes `machine` rows.

Names are skipped where another source fills them: name days are names and are never
translated; city, animal, plant and public-holiday names come from Wikidata and
python-holidays as approved rows (`NAMES_FROM_ELSEWHERE`). `--fill-names` lets a later run
machine-translate the names those imports left missing (never name days).

The translations are kept as a translation memory in the repo, `seed/translations/machine/`, one
file per language mapping `services.source_hash(source text)` to the translated text, plus
`en.json` with the source texts for reviewers. Keying by source text means a text that
appears on many events (the name-day blurbs, repeated emoji facts) is translated once, and a
source edit automatically orphans its old translation. `load` applies the memory to a
database; `run` translates what the memory lacks with a backend and adds it to the memory.

Backends are pluggable (`BACKENDS`): `anthropic` calls the Claude API (`ANTHROPIC_API_KEY`
or an `ant auth login` profile, model from `CT_TRANSLATE_MODEL`). Without an API key,
`export` writes the pending texts to a JSONL file and `import` reads translations back, so
any tool or person can fill them.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import services
from .config import LANGUAGES, SOURCE_LANG

SEED_DIR = Path(__file__).resolve().parent.parent / "seed" / "translations" / "machine"

# Calendar slugs whose event *names* are filled by another importer (Wikidata labels,
# python-holidays local names) or are names that are never translated (name days).
NAME_DAY_PREFIX = "name-days-"
NAMES_FROM_ELSEWHERE = re.compile(
    r"^(animals|cities|fruit-and-vegetable-of-the-day|[a-z-]+-public-holidays|name-days-.+)$"
)

FIELDS = {"event": ("name", "description"), "calendar": ("title", "blurb")}


def tier_langs(spec: str) -> list[str]:
    """`tier1`, `tier2`, `all` or a comma list of codes -> language codes, in config order."""
    out: list[str] = []
    for part in (p.strip() for p in spec.split(",") if p.strip()):
        if part in ("tier1", "tier2", "all"):
            want = {"tier1": (1,), "tier2": (2,), "all": (1, 2)}[part]
            out += [c for c, (_, t) in LANGUAGES.items() if t in want]
        elif part in LANGUAGES and part != SOURCE_LANG:
            out.append(part)
        else:
            raise ValueError(f"unknown language {part!r}")
    return list(dict.fromkeys(out))


# ------------------------------------------------------------------ what needs doing


@dataclass(frozen=True, slots=True)
class Job:
    """One field of one event or calendar that needs a machine translation in `lang`."""

    kind: str  # event | calendar
    target_id: int
    field: str
    lang: str
    text: str
    deck: str  # a calendar slug, as context for the translator
    scope: str = "WW"  # the event's country (ISO code) or WW, as context

    @property
    def hash(self) -> str:
        return services.source_hash(self.text)


def _site_events(conn: sqlite3.Connection) -> list[dict]:
    """Public site events with the slugs of the site calendars that hold them."""
    rows = conn.execute(
        """SELECT e.id, e.name, e.description, e.source_lang, e.scope,
                  (SELECT group_concat(c.slug, ' ') FROM calendar_events ce
                     JOIN calendars c ON c.id = ce.calendar_id
                    WHERE ce.event_id = e.id AND c.owner_id IS NULL) AS decks
           FROM events e
           WHERE e.owner_id IS NULL AND e.status = 'public' AND e.hidden = 0
           ORDER BY e.month, e.day, e.id"""
    ).fetchall()
    for r in rows:
        r["decks"] = sorted((r["decks"] or "").split())
    return rows


def _existing(conn: sqlite3.Connection, column: str) -> dict[tuple[int, str, str], dict]:
    """(target, lang, field) -> {status: source_hash} for the shown statuses."""
    out: dict[tuple[int, str, str], dict] = defaultdict(dict)
    for t in conn.execute(
        f"SELECT {column} AS target, lang, field, status, source_hash FROM translations"
        f" WHERE {column} IS NOT NULL AND status IN ('approved', 'machine')"
    ):
        out[(t["target"], t["lang"], t["field"])][t["status"]] = t["source_hash"]
    return out


def _name_wanted(decks: list[str], fill_names: bool) -> bool:
    if any(d.startswith(NAME_DAY_PREFIX) for d in decks):
        return False  # a name day is a name, in every language
    if fill_names or not decks:
        return True
    return not all(NAMES_FROM_ELSEWHERE.match(d) for d in decks)


def find_jobs(
    conn: sqlite3.Connection,
    langs: Iterable[str],
    *,
    decks: Iterable[str] | None = None,
    fill_names: bool = False,
) -> list[Job]:
    """Every (target, field, lang) that has no approved translation and no up-to-date
    machine one. `decks` limits it to events in those calendar slugs (and those calendars'
    own title/blurb); the library events in no calendar count as the deck `library`."""
    langs = list(langs)
    only = set(decks) if decks else None
    jobs: list[Job] = []

    def need(have: dict, text: str) -> bool:
        if "approved" in have:
            return False  # a person's or a trusted import's text always wins
        return have.get("machine") != services.source_hash(text)

    seen = _existing(conn, "calendar_id")
    for c in conn.execute(
        "SELECT id, slug, title, blurb, source_lang FROM calendars"
        " WHERE owner_id IS NULL AND hidden = 0 ORDER BY id"
    ).fetchall():
        if only is not None and c["slug"] not in only:
            continue
        for f in FIELDS["calendar"]:
            if not c[f].strip():
                continue
            for lang in langs:
                if lang != c["source_lang"] and need(seen.get((c["id"], lang, f), {}), c[f]):
                    jobs.append(Job("calendar", c["id"], f, lang, c[f], c["slug"]))

    seen = _existing(conn, "event_id")
    for e in _site_events(conn):
        event_decks = e["decks"] or ["library"]
        if only is not None and not only.intersection(event_decks):
            continue
        deck = (
            event_decks[0]
            if len(event_decks) == 1
            else next((d for d in event_decks if d != services.OFFICIAL_SLUG), event_decks[0])
        )
        for f in FIELDS["event"]:
            if not e[f].strip() or (f == "name" and not _name_wanted(e["decks"], fill_names)):
                continue
            for lang in langs:
                if lang != e["source_lang"] and need(seen.get((e["id"], lang, f), {}), e[f]):
                    jobs.append(Job("event", e["id"], f, lang, e[f], deck, e["scope"]))
    return jobs


def size(jobs: list[Job]) -> dict:
    """Rows to write, and the unique texts (what a translator actually sees) per language."""
    per_lang: dict[str, dict[str, str]] = defaultdict(dict)
    for j in jobs:
        per_lang[j.lang][j.hash] = j.text
    texts = {h: t for d in per_lang.values() for h, t in d.items()}
    return {
        "rows": len(jobs),
        "languages": len(per_lang),
        "unique_texts": len(texts),
        "unique_chars": sum(len(t) for t in texts.values()),
        "texts_x_languages": sum(len(d) for d in per_lang.values()),
        "chars_x_languages": sum(len(t) for d in per_lang.values() for t in d.values()),
    }


# ------------------------------------------------------------------ translation memory


@dataclass
class Memory:
    """seed/translations/machine/: `<lang>.json` = {"lang", "strings": {source_hash: text},
    "origins": {source_hash: origin}} and `en.json` = {"strings": {source_hash: source}}."""

    root: Path
    strings: dict[str, dict[str, str]] = field(default_factory=dict)  # lang -> hash -> text
    origins: dict[str, dict[str, str]] = field(default_factory=dict)  # lang -> hash -> origin
    sources: dict[str, str] = field(default_factory=dict)  # hash -> English source
    dirty: set[str] = field(default_factory=set)

    @classmethod
    def load(cls, root: Path | None = None) -> Memory:
        root = root or SEED_DIR
        m = cls(root)
        if (root / "en.json").exists():
            m.sources = json.loads((root / "en.json").read_text())["strings"]
        for p in sorted(root.glob("*.json")):
            if p.stem == SOURCE_LANG:
                continue
            d = json.loads(p.read_text())
            default = d.get("origin", "machine")
            m.strings[d["lang"]] = d["strings"]
            m.origins[d["lang"]] = {h: d.get("origins", {}).get(h, default) for h in d["strings"]}
        return m

    def get(self, lang: str, text: str) -> str | None:
        return self.strings.get(lang, {}).get(services.source_hash(text))

    def put(self, lang: str, source: str, text: str, origin: str) -> None:
        h = services.source_hash(source)
        self.sources[h] = source
        self.strings.setdefault(lang, {})[h] = text
        self.origins.setdefault(lang, {})[h] = origin
        self.dirty.add(lang)

    def save(self) -> None:
        if not self.dirty:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        for lang in sorted(self.dirty):
            # the most common origin is the file default; only the exceptions are listed
            counts: dict[str, int] = defaultdict(int)
            for o in self.origins[lang].values():
                counts[o] += 1
            default = max(counts, key=counts.get) if counts else ""
            body = {
                "lang": lang,
                "origin": default,
                "origins": {h: o for h, o in sorted(self.origins[lang].items()) if o != default},
                "strings": dict(sorted(self.strings[lang].items())),
            }
            _write_json(self.root / f"{lang}.json", body)
        _write_json(self.root / "en.json", {"strings": dict(sorted(self.sources.items()))})
        self.dirty.clear()

    def origin(self, lang: str, text: str) -> str:
        return self.origins.get(lang, {}).get(services.source_hash(text), "machine")


def _write_json(path: Path, body: dict) -> None:
    path.write_text(json.dumps(body, ensure_ascii=False, indent=0) + "\n")


def apply_memory(conn: sqlite3.Connection, jobs: list[Job], memory: Memory) -> list[Job]:
    """Save every job the memory can answer as a machine row; return the rest."""
    left = []
    for j in jobs:
        text = memory.get(j.lang, j.text)
        if text is None:
            left.append(j)
            continue
        services.save_translation(
            conn, field=j.field, lang=j.lang, text=text, status="machine",
            origin=memory.origin(j.lang, j.text),
            **{"event_id" if j.kind == "event" else "calendar_id": j.target_id},
        )  # fmt: skip
    return left


# ------------------------------------------------------------------ backends


@dataclass(frozen=True, slots=True)
class Item:
    """One unique text to translate, with the field and deck it comes from."""

    hash: str
    text: str
    field: str
    deck: str
    scope: str = "WW"


Backend = Callable[[list[Item], str], dict[str, str]]  # items, lang -> {hash: text}

GUIDE = """You translate short calendar texts for celebratetoday.app, a site and Pebble \
watch app that lists special days. Translate each item from English into {language} ({code}).
Each item has a `field`, the `deck` (calendar) it is from and a `country` (ISO code, WW for
worldwide) for context.

- Natural, idiomatic {language} that a native speaker would write; not word for word.
- Keep it as short as the English, or shorter. These show on a small watch screen.
- A `name` is a title: no full stop, capitalised the way {language} writes titles.
- A `description` or `blurb` is one or two plain sentences, same facts, nothing added.
- Proper names of people, places, companies and works: use the established {language} form
  if one exists, else keep the original. If a fact rests on an English name or wordplay
  (e.g. a name that is different in {language}), give the English name in brackets once.
- Words quoted in another language (a holiday's or a feast's own name, "jmeniny", Cyrillic)
  stay as written. If that language is {language}, drop the "in {language}" around them.
- Keep years, codes such as U+1F386, version numbers and times exactly. Other numbers and
  dates may use {language} formatting (2,5 mln; 22 September -> local order), same values.
- Observance names such as "National Pizza Day" from one country (country is not WW): do not
  write "national", which would read as the reader's own nation; translate as "Pizza Day",
  or name the country if the day is about that country itself.
- "Library" in a blurb means the site's collection of events, not a book library.
- Plain text: no quotes, notes or explanations around the translation."""


def anthropic_backend(model: str | None = None) -> Backend:
    """The Claude API through the official SDK (`pip install anthropic`). Credentials come
    from ANTHROPIC_API_KEY or an `ant auth login` profile; the model from
    CT_TRANSLATE_MODEL."""
    import anthropic  # optional dependency: `uv sync --extra translate`

    client = anthropic.Anthropic()
    model = model or os.environ.get("CT_TRANSLATE_MODEL", "claude-opus-5-5")
    schema = {
        "type": "object",
        "properties": {
            "translations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"id": {"type": "string"}, "text": {"type": "string"}},
                    "required": ["id", "text"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["translations"],
        "additionalProperties": False,
    }

    def translate(items: list[Item], lang: str) -> dict[str, str]:
        # short ids keep the answer small; they map back to source hashes below
        payload = [
            {"id": str(n), "field": it.field, "deck": it.deck, "country": it.scope,
             "text": it.text}
            for n, it in enumerate(items, 1)
        ]  # fmt: skip
        with client.messages.stream(
            model=model,
            max_tokens=64000,
            system=GUIDE.format(language=_english_name(lang), code=lang),
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            messages=[
                {
                    "role": "user",
                    "content": "Translate the `text` of each item. Answer with every id.\n"
                    + json.dumps(payload, ensure_ascii=False),
                }
            ],
        ) as stream:
            msg = stream.get_final_message()
        if msg.stop_reason != "end_turn":
            raise RuntimeError(f"{lang}: the model stopped with {msg.stop_reason}")
        text = next(b.text for b in msg.content if b.type == "text")
        by_id = {str(n): it.hash for n, it in enumerate(items, 1)}
        return {
            by_id[t["id"]]: t["text"] for t in json.loads(text)["translations"] if t["id"] in by_id
        }

    translate.origin = f"machine:{model}"  # type: ignore[attr-defined]
    return translate


BACKENDS: dict[str, Callable[..., Backend]] = {"anthropic": anthropic_backend}

ENGLISH_NAMES = {
    "lt": "Lithuanian", "lv": "Latvian", "et": "Estonian", "pl": "Polish", "cs": "Czech",
    "sk": "Slovak", "hu": "Hungarian", "hr": "Croatian", "bg": "Bulgarian", "el": "Greek",
    "sv": "Swedish", "fi": "Finnish", "es": "Spanish", "pt": "Portuguese", "de": "German",
    "fr": "French", "it": "Italian", "ja": "Japanese", "zh-Hans": "Simplified Chinese",
    "ko": "Korean", "id": "Indonesian", "th": "Thai",
}  # fmt: skip


def _english_name(code: str) -> str:
    return ENGLISH_NAMES.get(code, LANGUAGES[code][0])


# ------------------------------------------------------------------ checks and batches


def check(item: Item, text: object) -> str | None:
    """The cleaned translation, or None when it can't be used (empty, too long, a code or
    number from the source went missing). Too long means past the column cap or well past
    the source, since watch text has to stay short."""
    if not isinstance(text, str):
        return None
    out = " ".join(text.split())
    if not out or len(out) > services.TRANSLATION_MAX[item.field]:
        return None
    if len(out) > max(len(item.text) * 2, len(item.text) + 40):
        return None
    for token in re.findall(r"U\+[0-9A-F]{4,6}|\b\d{3,4}\b", item.text):
        if token not in out:
            return None
    return out


def pending_items(jobs: list[Job]) -> dict[str, list[Item]]:
    """lang -> unique texts still to translate, in job order."""
    out: dict[str, dict[str, Item]] = defaultdict(dict)
    for j in jobs:
        out[j.lang].setdefault(j.hash, Item(j.hash, j.text, j.field, j.deck, j.scope))
    return {lang: list(d.values()) for lang, d in out.items()}


def batches(items: list[Item], max_items: int = 60, max_chars: int = 6000) -> list[list[Item]]:
    """Group by deck (shared context), then cut by count and size."""
    by_deck: dict[str, list[Item]] = defaultdict(list)
    for it in items:
        by_deck[it.deck].append(it)
    out: list[list[Item]] = []
    for group in by_deck.values():
        cur: list[Item] = []
        chars = 0
        for it in group:
            if cur and (len(cur) >= max_items or chars + len(it.text) > max_chars):
                out.append(cur)
                cur, chars = [], 0
            cur.append(it)
            chars += len(it.text)
        if cur:
            out.append(cur)
    return out


def add_results(
    memory: Memory, items: list[Item], lang: str, results: dict[str, object], origin: str
) -> tuple[int, list[Item]]:
    """Check each result and add the good ones to the memory. Returns (added, rejected)."""
    added, bad = 0, []
    for it in items:
        text = check(it, results.get(it.hash))
        if text is None:
            bad.append(it)
        else:
            memory.put(lang, it.text, text, origin)
            added += 1
    return added, bad
