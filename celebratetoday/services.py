"""Domain logic. Every function takes an open connection first; handlers stay thin.

Vocabulary: an *event* is one observance on a day of the year, with a key emoji;
a *day* is an mm-dd page listing its events; a *calendar* collects events and is what
a watch loads (`export_payload`).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import cache
from pathlib import Path
from urllib.parse import unquote, urlsplit

from markupsafe import Markup

from . import bluesky, dates, db, emoji, i18n, mastodon, memo, moving
from .config import settings
from .slugs import private_slug, slugify, unique_slug

# ----------------------------------------------------------------------- users


def upsert_user(conn: sqlite3.Connection, instance: str, account: mastodon.RemoteAccount) -> dict:
    """Create or refresh a user from their profile. The OAuth token is deliberately not kept."""
    ts = db.iso(db.now())
    # Mastodon: user@server. Bluesky: the handle, which is already a domain name.
    acct = account.username if instance == bluesky.INSTANCE else f"{account.username}@{instance}"
    acct = acct.lower()
    # The acct is unique: a stale row that held this name (the account was renamed
    # or deleted and re-registered) gives it up.
    conn.execute(
        "UPDATE users SET acct = acct || '~' || id"
        " WHERE acct = ? AND NOT (instance = ? AND remote_id = ?)",
        (acct, instance, account.remote_id),
    )
    if account.partial:
        known = conn.execute(
            "SELECT display_name, avatar_url, account_created_at FROM users"
            " WHERE instance = ? AND remote_id = ?",
            (instance, account.remote_id),
        ).fetchone()
        if known:
            account = replace(
                account,
                display_name=known["display_name"],
                avatar_url=known["avatar_url"],
                created_at=known["account_created_at"],
            )
    conn.execute(
        """INSERT INTO users (instance, remote_id, acct, username, display_name, avatar_url,
                              profile_url, account_created_at, created_at, last_login_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(instance, remote_id) DO UPDATE SET
             acct=excluded.acct, username=excluded.username, display_name=excluded.display_name,
             avatar_url=excluded.avatar_url, profile_url=excluded.profile_url,
             account_created_at=excluded.account_created_at,
             last_login_at=excluded.last_login_at""",
        (
            instance,
            account.remote_id,
            acct,
            account.username,
            account.display_name,
            account.avatar_url,
            account.profile_url,
            account.created_at,
            ts,
            ts,
        ),
    )
    return conn.execute(
        "SELECT * FROM users WHERE instance = ? AND remote_id = ?", (instance, account.remote_id)
    ).fetchone()


def get_user(conn: sqlite3.Connection, user_id: int) -> dict | None:
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def get_user_by_acct(conn: sqlite3.Connection, acct: str) -> dict | None:
    acct = acct.strip().lstrip("@").lower()
    return conn.execute("SELECT * FROM users WHERE acct = ?", (acct,)).fetchone()


def is_admin(user: dict | None) -> bool:
    return bool(user) and bool(user["is_admin"]) and not user["banned"]


def set_admin(conn: sqlite3.Connection, acct: str, on: bool) -> dict | None:
    user = get_user_by_acct(conn, acct)
    if user:
        conn.execute("UPDATE users SET is_admin = ? WHERE id = ?", (int(on), user["id"]))
    return user


def set_banned(conn: sqlite3.Connection, acct: str, on: bool) -> dict | None:
    """Banning also takes the user's public events and calendars off the site."""
    user = get_user_by_acct(conn, acct)
    if user:
        conn.execute("UPDATE users SET banned = ? WHERE id = ?", (int(on), user["id"]))
    return user


# ----------------------------------------------------------------------- shared


class InputError(Exception):
    """A user-facing validation error.

    `message` is English text with `{placeholders}` that `params` fill in. `str(exc)` is that
    English sentence (the JSON API and logs use it); pages show `exc.template` and `exc.params`
    translated at display time (`ui.tr`, see `web.flash` and `web.render`), so a message's
    values never need to be spliced into the English before it is looked up."""

    def __init__(self, message: str, **params):
        super().__init__(message.format(**params) if params else message)
        self.template = message
        self.params = params


def clean_text(value: object, limit: int) -> str:
    text = value if isinstance(value, str) else ""
    text = "".join(c for c in text if c.isprintable() or c == " ")
    return " ".join(text.split())[:limit]


def clean_url(value: object) -> str:
    url = clean_text(value, URL_MAX + 1)
    if not url:
        return ""
    if not url.startswith("https://") or len(url) > URL_MAX or " " in url:
        raise InputError("The link must be an https:// URL.")
    return url


# ----------------------------------------------------------------------- events

EVENT_STATUSES = ("private", "pending", "public", "rejected")
NAME_MAX = 80
DESCRIPTION_MAX = 300
URL_MAX = 500
MAX_LINKS = 8  # source links a person can give one event
MAX_COUNTRIES = 40  # more than that is worldwide
MAX_DATES = 60  # of one event
WORLDWIDE = "WW"
COUNTRIES: dict[str, str] = json.loads((Path(__file__).parent / "countries.json").read_text())
YEAR_MIN, YEAR_MAX = 2000, 2100
MAX_TAGS = 6

# The tag vocabulary. Events are tagged from this list only (users and the LLM cleanup
# alike), so browsing by tag stays tidy. Add to it here; existing events keep working.
TAGS = {
    "food": "Food & cooking",
    "drink": "Drinks",
    "sweets": "Sweets & snacks",
    "animals": "Animals & pets",
    "plants": "Plants & gardening",
    "nature": "Nature & outdoors",
    "environment": "Environment & climate",
    "weather": "Weather & seasons",
    "space": "Space & astronomy",
    "science": "Science & maths",
    "tech": "Technology & internet",
    "health": "Health & medicine",
    "mind": "Mental health & wellbeing",
    "fitness": "Fitness & sport",
    "games": "Games & play",
    "arts": "Arts & crafts",
    "music": "Music & dance",
    "film": "Film, TV & comics",
    "books": "Books & writing",
    "language": "Language & communication",
    "history": "History & remembrance",
    "culture": "Culture & heritage",
    "people": "People & professions",
    "family": "Family & friends",
    "kids": "Children & youth",
    "love": "Love & kindness",
    "community": "Community & volunteering",
    "rights": "Human rights & equality",
    "peace": "Peace & diplomacy",
    "education": "Education & libraries",
    "work": "Work & business",
    "money": "Money & economy",
    "safety": "Safety & awareness",
    "travel": "Travel & places",
    "transport": "Transport & vehicles",
    "home": "Home & household",
    "fashion": "Fashion & beauty",
    "humor": "Silly & fun",
    "faith": "Faith & tradition",
    "military": "Military & veterans",
    "politics": "Politics & government",
    "holiday": "Public holidays",  # a day off by law; set by the country specs
}

SORTS = {
    "likes": "likes DESC, e.popularity DESC, e.name COLLATE NOCASE",
    "newest": "e.created_at DESC, e.id DESC",
    "name": "e.name COLLATE NOCASE",
    "date": "e.month, e.day, likes DESC, e.popularity DESC, e.name COLLATE NOCASE",
}

EVENT_SELECT = """
SELECT e.*, u.acct AS owner_acct, u.display_name AS owner_name, u.banned AS owner_banned,
       (SELECT COUNT(*) FROM event_likes l WHERE l.event_id = e.id) AS likes
FROM events e LEFT JOIN users u ON u.id = e.owner_id
"""
# The same by date: a moving event has a row per year, with that year's date (db.py). Always
# filter it by year, or by a date and a year.
OCCURRENCE_SELECT = EVENT_SELECT.replace("FROM events e", "FROM occurrences e", 1)


def clean_tags(value: object) -> str:
    """Space-separated tags from the vocabulary, deduplicated, in the order given."""
    raw = value.split() if isinstance(value, str) else value if isinstance(value, list) else []
    seen: dict[str, None] = {}
    for t in raw:
        t = str(t).strip().lower()
        if t in TAGS:
            seen[t] = None
    return " ".join(list(seen)[:MAX_TAGS])


def get_event(conn: sqlite3.Connection, event_id: int) -> dict | None:
    return conn.execute(EVENT_SELECT + " WHERE e.id = ?", (event_id,)).fetchone()


def get_event_by_slug(conn: sqlite3.Connection, slug: str) -> dict | None:
    return conn.execute(EVENT_SELECT + " WHERE e.slug = ?", (slug,)).fetchone()


def next_date(conn: sqlite3.Connection, event: dict, today: date | None = None) -> dict:
    """`event` as its own page shows it: a moving one takes the date it next falls on (its
    last known one when there is none ahead), so `year` is that date's."""
    if not event["moves"]:
        return event
    today = today or dates.today()
    at = conn.execute(
        "SELECT year, month, day FROM event_dates WHERE event_id = ?"
        " ORDER BY (year, month, day) < (?, ?, ?),"
        " CASE WHEN (year, month, day) < (?, ?, ?) THEN -year ELSE year END LIMIT 1",
        (event["id"], *(today.year, today.month, today.day) * 2),
    ).fetchone()
    return {**event, **at} if at else event


def set_event_dates(conn: sqlite3.Connection, event_id: int, when: list[date]) -> bool:
    """Make an event a moving one with exactly these dates. Returns whether that changed it."""
    want = sorted({(d.year, d.month, d.day) for d in when})
    have = conn.execute(
        "SELECT year, month, day FROM event_dates WHERE event_id = ? ORDER BY year, month, day",
        (event_id,),
    ).fetchall()
    moves = conn.execute("SELECT moves FROM events WHERE id = ?", (event_id,)).fetchone()["moves"]
    if moves and [(h["year"], h["month"], h["day"]) for h in have] == want:
        return False
    conn.execute(
        "UPDATE events SET moves = 1, updated_at = ? WHERE id = ?", (db.iso(db.now()), event_id)
    )
    conn.execute("DELETE FROM event_dates WHERE event_id = ?", (event_id,))
    conn.executemany(
        "INSERT INTO event_dates (event_id, year, month, day) VALUES (?, ?, ?, ?)",
        [(event_id, *d) for d in want],
    )
    return True


def import_moving(conn: sqlite3.Connection, entries: list[dict]) -> tuple[int, list[dict]]:
    """Give library events that move their date in each year, from seed/moving.json rows
    {name, month, day, rule | dates} (see moving.py); month/day are the event's in
    seed/events.json. Idempotent. Returns (events changed, rows with no such event)."""
    changed, missing = 0, []
    for row in entries:
        e = conn.execute(
            "SELECT id FROM events WHERE lower(name) = lower(?) AND month = ? AND day = ?"
            " AND year IS NULL AND owner_id IS NULL AND status = 'public'",
            (row["name"], row["month"], row["day"]),
        ).fetchone()
        if e:
            changed += set_event_dates(conn, e["id"], moving.dates_for(row))
        else:
            missing.append(row)
    return changed, missing


def event_dates(conn: sqlite3.Connection, event: dict) -> list[date]:
    """The dates an event is only on, in order; [] for one on the same date every year."""
    if not event["moves"]:
        return [date(event["year"], event["month"], event["day"])] if event["year"] else []
    rows = conn.execute(
        "SELECT year, month, day FROM event_dates WHERE event_id = ? ORDER BY year, month, day",
        (event["id"],),
    ).fetchall()
    return [date(r["year"], r["month"], r["day"]) for r in rows]


def countries_of(event: dict) -> list[str]:
    """The codes an event is observed in: ["WW"], or one or more countries."""
    return [event["scope"], *(event.get("also_in") or "").split()]


def links_of(event: dict) -> list[str]:
    """The links given with an event itself (not the curated `event_sources`)."""
    return [u for u in (event["url"], *(event.get("links") or "").split("\n")) if u]


def dates_locked(event: dict) -> bool:
    """A library event that moves gets its dates from seed/moving.json, not from the form."""
    return bool(event["moves"]) and event["owner_id"] is None


def event_url(event: dict) -> str:
    return f"/e/{event['slug']}"


def can_edit_event(event: dict | None, user: dict | None) -> bool:
    if not event or not user:
        return False
    return is_admin(user) or event["owner_id"] == user["id"]


def can_view_event(conn: sqlite3.Connection, event: dict | None, user: dict | None) -> bool:
    """Public events to everyone; the owner's own to them and admins; and a private event
    of a public calendar to whoever can see that calendar (like sticker.homes' homes)."""
    if not event:
        return False
    if can_edit_event(event, user):
        return True
    if event["hidden"] or event["owner_banned"]:
        return False
    if event["status"] == "public":
        return True
    return bool(
        conn.execute(
            """SELECT 1 FROM calendar_events ce JOIN calendars c ON c.id = ce.calendar_id
               LEFT JOIN users u ON u.id = c.owner_id
               WHERE ce.event_id = ? AND c.is_public = 1 AND c.hidden = 0
                 AND COALESCE(u.banned, 0) = 0 AND c.owner_id IS ?""",
            (event["id"], event["owner_id"]),
        ).fetchone()
    )


def can_use_event(event: dict | None, user: dict | None) -> bool:
    """May `user` put this event into a calendar? Library events, or their own."""
    if not event or not user or event["hidden"]:
        return False
    return event["status"] == "public" or event["owner_id"] == user["id"] or is_admin(user)


def _viewer_sql(user: dict | None) -> tuple[str, dict]:
    """WHERE fragment for the events a viewer sees in lists: the library plus their own."""
    if user:
        return (
            "((e.status = 'public' AND e.hidden = 0 AND COALESCE(u.banned, 0) = 0)"
            " OR e.owner_id = :viewer)",
            {"viewer": user["id"]},
        )
    return "(e.status = 'public' AND e.hidden = 0 AND COALESCE(u.banned, 0) = 0)", {}


def _fields(data: dict, *, current: dict | None = None, allow_blank_emoji: bool = False) -> dict:
    """Validate the editable fields of an event from a form/JSON dict."""
    out: dict = {}
    cur = current or {}
    name = clean_text(data.get("name", cur.get("name")), NAME_MAX)
    if not name:
        raise InputError("Give the event a name.")
    out["name"] = name
    picked = emoji.normalize(data.get("emoji", cur.get("emoji")))
    if not picked and allow_blank_emoji:
        picked = ""  # site-owned events (curated sets, imports) may have none
    elif not picked:
        raise InputError(
            "Pick an emoji the Pebble can draw: a single emoji, no flags (they all look the same)."
        )
    out["emoji"] = picked
    # The form says "yearly" or "dates"; importers say neither and give month, day and year.
    repeat = data.get("repeat")
    when = _dates(data.get("date")) if repeat == "dates" else []
    out["on_dates"] = when if len(when) > 1 else []
    first = when[0] if when else None
    try:
        month, day = (
            (first.month, first.day)
            if first
            else (int(data.get("month", cur.get("month"))), int(data.get("day", cur.get("day"))))
        )
    except (TypeError, ValueError):
        raise InputError("Pick a date.") from None
    if not dates.is_valid(month, day):
        raise InputError("That isn't a real day of the year.")
    out["month"], out["day"] = month, day
    year = first.year if first else None if repeat else data.get("year", cur.get("year"))
    if year in ("", None):
        year = None
    else:
        try:
            year = int(year)
        except (TypeError, ValueError):
            raise InputError("Year must be a number, or empty for every year.") from None
        if not YEAR_MIN <= year <= YEAR_MAX:
            raise InputError(
                "Year must be between {first} and {last}.", first=YEAR_MIN, last=YEAR_MAX
            )
    out["year"] = None if out["on_dates"] else year
    out["scope"], out["also_in"] = _countries(
        data.get("scope", countries_of(cur) if cur else WORLDWIDE)
    )
    out["tags"] = clean_tags(data.get("tags", cur.get("tags", "")))
    out["description"] = clean_text(
        data.get("description", cur.get("description", "")), DESCRIPTION_MAX
    )
    out["url"], out["links"] = _links(data.get("url", links_of(cur) if cur else ""))
    out["source_lang"] = _source_lang(data.get("source_lang", cur.get("source_lang")))
    return out


def _values(value: object) -> list[str]:
    """A form field that may be repeated: one text, or a list of them."""
    return [v for v in (value if isinstance(value, list) else [value]) if isinstance(v, str)]


def _countries(value: object) -> tuple[str, str]:
    """(first country, the others) from codes in a list or a text ("LT LV"). Naming countries
    beats Worldwide, which the form's first box starts on."""
    codes = list(dict.fromkeys(" ".join(_values(value)).upper().split())) or [WORLDWIDE]
    if any(c not in COUNTRIES for c in codes):
        raise InputError("Pick a country, or Worldwide.")
    codes = [c for c in codes if c != WORLDWIDE] or [WORLDWIDE]
    if len(codes) > MAX_COUNTRIES:
        raise InputError("Pick at most {n} countries, or Worldwide.", n=MAX_COUNTRIES)
    return codes[0], " ".join(codes[1:])


def _links(value: object) -> tuple[str, str]:
    """(first link, the others one per line) from one link or a list."""
    urls = list(dict.fromkeys(u for v in _values(value) if (u := clean_url(v))))
    if len(urls) > MAX_LINKS:
        raise InputError("An event can have at most {n} source links.", n=MAX_LINKS)
    return (urls[0] if urls else ""), "\n".join(urls[1:])


def _dates(value: object) -> list[date]:
    """The form's date boxes, in order; empty ones are skipped."""
    out = set()
    for v in _values(value):
        if not v.strip():
            continue
        try:
            d = date.fromisoformat(v.strip())
        except ValueError:
            raise InputError("That isn't a real day of the year.") from None
        if not YEAR_MIN <= d.year <= YEAR_MAX:
            raise InputError(
                "Year must be between {first} and {last}.", first=YEAR_MIN, last=YEAR_MAX
            )
        out.add(d)
    if not out:
        raise InputError("Pick a date.")
    if len(out) > MAX_DATES:
        raise InputError("An event can have at most {n} dates.", n=MAX_DATES)
    return sorted(out)


def _source_lang(value: object) -> str:
    """The language a text is written in: a supported code, or the default (English)."""
    if value in ("", None):
        return i18n.SOURCE_LANG
    lang = i18n.normalize_lang(value)
    if not lang:
        raise InputError("Pick one of the supported languages.")
    return lang


def find_duplicate(
    conn: sqlite3.Connection, f: dict, *, owner_id: int | None, status: str, skip: int = 0
) -> dict | None:
    """Library events collide with other library events; a private one only with the same
    owner's own, so a private "Christmas" can sit beside the public one. A moving event is
    found under the date it was imported with, and as a one-year event on any of its dates
    (first: "Easter 2027" in a country's holidays is the library's Easter). `f` with several
    dates of its own (`on_dates`) collides on any of them."""
    if status == "public":
        where, params = "status = 'public'", ()
    else:
        where, params = "status != 'public' AND owner_id IS ?", (owner_id,)
    days = [(d.month, d.day, d.year) for d in f.get("on_dates") or ()]
    for at in days or [(f["month"], f["day"], f["year"])]:
        if dup := _event_on(conn, f["name"], at, where, params, skip):
            return dup
    return None


def _event_on(
    conn: sqlite3.Connection, name: str, at: tuple, where: str, params: tuple, skip: int
) -> dict | None:
    return conn.execute(
        "SELECT id, slug, name FROM events WHERE id IN"
        " (SELECT id FROM events WHERE month = ? AND day = ? AND year IS ?"
        " UNION ALL SELECT event_id FROM event_dates WHERE month = ? AND day = ? AND year = ?)"
        f" AND lower(name) = lower(?) AND id != ? AND {where} ORDER BY moves DESC",
        (*at * 2, name, skip, *params),
    ).fetchone()


def events_today(conn: sqlite3.Connection, user_id: int) -> int:
    since = db.now().strftime("%Y-%m-%dT00:00:00Z")
    return conn.execute(
        "SELECT COUNT(*) AS n FROM events WHERE owner_id = ? AND created_at >= ?",
        (user_id, since),
    ).fetchone()["n"]


def create_event(
    conn: sqlite3.Connection,
    user: dict | None,
    data: dict,
    *,
    source: str = "user",
    status: str = "private",
) -> dict:
    """A new event. Users create private ones; the importer passes status='public'."""
    f = _fields(data, allow_blank_emoji=user is None)
    if user and not is_admin(user):
        if events_today(conn, user["id"]) >= settings.events_per_day:
            raise InputError("That's today's limit for new events. Come back tomorrow!")
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM events WHERE owner_id = ?", (user["id"],)
        ).fetchone()["n"]
        if n >= settings.user_max_events:
            raise InputError("You have {n} events, which is the limit.", n=n)
    owner = user["id"] if user else None
    if dup := find_duplicate(conn, f, owner_id=owner, status=status):
        raise InputError("“{name}” already exists on that day.", name=dup["name"])
    ts = db.iso(db.now())
    base = slugify(f["name"], f["year"]) if status == "public" else private_slug()
    slug = unique_slug(conn, "events", base)
    cur = conn.execute(
        """INSERT INTO events (owner_id, slug, name, emoji, month, day, year, scope,
                               also_in, tags, description, url, links, source,
                               source_lang, status, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            owner, slug, f["name"], f["emoji"], f["month"], f["day"], f["year"], f["scope"],
            f["also_in"], f["tags"], f["description"], f["url"], f["links"], source,
            f["source_lang"], status, ts, ts,
        ),
    )  # fmt: skip
    if f["on_dates"]:
        set_event_dates(conn, cur.lastrowid, f["on_dates"])
    return get_event(conn, cur.lastrowid)


WIKIDATA_SOURCE = "wikidata"


def import_wikidata(conn: sqlite3.Connection, spec: dict) -> dict[str, int]:
    """Load seed/wikidata/observances.json (scripts/wikidata_observances.py build):
    {"events": [{qid, name, emoji, month, day, year, scope, tags, description, url,
    popularity}], "duplicates": [{qid, name, month, day, popularity}]}.

    An event is found by its Wikidata item, else by name and date in the library (then it is
    linked, not duplicated); new ones are public library events with source `wikidata`. The
    spec wins for its own events' fields; a library event from elsewhere only gets the
    popularity and the link. `duplicates` are library events Wikidata has under another name:
    they get its popularity. A `wikidata` event that left the spec is deleted unless someone
    put it in a calendar of their own. Run `ct curate` afterwards. Idempotent."""
    out = dict.fromkeys(("created", "updated", "linked", "boosted", "missing", "retired"), 0)
    now = db.iso(db.now())

    def link(eid: int, qid: str, popularity: int) -> None:
        conn.execute(
            "UPDATE events SET popularity = MAX(popularity, ?) WHERE id = ?", (popularity, eid)
        )
        if not conn.execute("SELECT 1 FROM events WHERE wikidata = ?", (qid,)).fetchone():
            conn.execute(
                "UPDATE events SET wikidata = ? WHERE id = ? AND wikidata IS NULL", (qid, eid)
            )

    keep: set[str] = set()
    for row in spec.get("events", []):
        qid, pop = str(row["qid"]), int(row.get("popularity") or 0)
        keep.add(qid)
        f = _fields(row)
        cur = conn.execute("SELECT * FROM events WHERE wikidata = ?", (qid,)).fetchone()
        if cur and cur["source"] == WIKIDATA_SOURCE:
            fields = [f[k] for k in ("emoji", "scope", "also_in", "tags", "description", "url")]
            # Popularity only rises: another item of the same name and day may have raised it.
            changed = conn.execute(
                "UPDATE events SET emoji = ?, scope = ?, also_in = ?, tags = ?, description = ?,"
                " url = ?, popularity = MAX(popularity, ?), updated_at = ? WHERE id = ?"
                " AND ((emoji, scope, also_in, tags, description, url) IS NOT (?, ?, ?, ?, ?, ?)"
                " OR popularity < ?)",
                (*fields, pop, now, cur["id"], *fields, pop),
            ).rowcount
            out["updated"] += changed
        elif cur:
            link(cur["id"], qid, pop)
        elif dup := find_duplicate(conn, f, owner_id=None, status="public"):
            link(dup["id"], qid, pop)
            out["linked"] += 1
        else:
            e = create_event(conn, None, row, source=WIKIDATA_SOURCE, status="public")
            conn.execute(
                "UPDATE events SET popularity = ?, wikidata = ? WHERE id = ?", (pop, qid, e["id"])
            )
            out["created"] += 1
    for row in spec.get("duplicates", []):
        e = conn.execute(
            "SELECT id FROM events WHERE owner_id IS NULL AND status = 'public'"
            " AND LOWER(name) = LOWER(?) AND month = ? AND day = ? ORDER BY year IS NOT NULL",
            (row["name"], int(row["month"]), int(row["day"])),
        ).fetchone()
        if e:
            link(e["id"], str(row["qid"]), int(row.get("popularity") or 0))
            out["boosted"] += 1
        else:
            out["missing"] += 1
    for r in conn.execute(
        "SELECT id, wikidata FROM events WHERE source = ?", (WIKIDATA_SOURCE,)
    ).fetchall():
        if r["wikidata"] in keep:
            continue
        used = conn.execute(
            "SELECT 1 FROM calendar_events ce JOIN calendars c ON c.id = ce.calendar_id"
            " WHERE ce.event_id = ? AND c.owner_id IS NOT NULL",
            (r["id"],),
        ).fetchone()
        if not used:
            conn.execute("DELETE FROM events WHERE id = ?", (r["id"],))
            out["retired"] += 1
    return out


# Names for the sites sources often point to; any other goes by its host name.
SOURCE_SITES = {
    "wikipedia.org": "Wikipedia",
    "wikidata.org": "Wikidata",
    "emojipedia.org": "Emojipedia",
    "un.org": "United Nations",
    "unesco.org": "UNESCO",
    "who.int": "WHO",
    "fao.org": "FAO",
}


def import_sources(conn: sqlite3.Connection, spec: dict) -> dict[str, int]:
    """Sync `event_sources` to seed/sources.json: {"events": [{name, month, day, year,
    "sources": [{title, url}]}], "calendars": {slug: [{title, url}]}}. An event is the public
    library event with that name and date, as `ct calendar import` finds it; `calendars` gives
    the same sources to everything in a site calendar (name days). The file is the whole truth:
    an event that isn't in it loses its sources. Idempotent."""
    want: dict[int, dict[str, str]] = {}  # event -> {url: title}, in order

    def add(event_id: int, sources: list[dict]) -> None:
        for s in sources:
            url, title = clean_url(s["url"]), clean_text(s["title"], NAME_MAX)
            if url and title:
                want.setdefault(event_id, {}).setdefault(url, title)

    missing = 0
    for row in spec.get("events", []):
        if e := find_duplicate(conn, row, owner_id=None, status="public"):
            add(e["id"], row["sources"])
        else:
            missing += 1
    for slug, sources in spec.get("calendars", {}).items():
        for r in conn.execute(
            "SELECT ce.event_id FROM calendar_events ce JOIN calendars c ON c.id = ce.calendar_id"
            " WHERE c.owner_id IS NULL AND c.slug = ?",
            (slug,),
        ).fetchall():
            add(r["event_id"], sources)
    have: dict[int, dict[str, str]] = {}
    for r in conn.execute("SELECT * FROM event_sources ORDER BY event_id, position").fetchall():
        have.setdefault(r["event_id"], {})[r["url"]] = r["title"]
    changed = [
        i for i in want.keys() | have.keys()
        if list(want.get(i, {}).items()) != list(have.get(i, {}).items())
    ]  # fmt: skip
    conn.executemany("DELETE FROM event_sources WHERE event_id = ?", [(i,) for i in changed])
    conn.executemany(
        "INSERT INTO event_sources (event_id, position, title, url) VALUES (?, ?, ?, ?)",
        [
            (i, n, title, url)
            for i in changed
            for n, (url, title) in enumerate(want.get(i, {}).items())
        ],
    )
    return {"events": len(want), "changed": len(changed), "missing": missing}


def event_sources(conn: sqlite3.Connection, event: dict) -> list[dict]:
    """What an event's page lists under Sources: the curated ones, then the event's own links
    that aren't among them. Each has url, title ('' for the own links), site (what to call the
    website), lang (the title's) and curated."""
    rows = conn.execute(
        "SELECT title, url FROM event_sources WHERE event_id = ? ORDER BY position", (event["id"],)
    ).fetchall()
    out = [{**r, "curated": True} for r in rows]
    known = {unquote(r["url"]) for r in rows}
    out += [
        {"title": "", "url": url, "curated": False}
        for url in links_of(event)
        if unquote(url) not in known
    ]
    for s in out:
        host = (urlsplit(s["url"]).hostname or "").removeprefix("www.")
        s["site"] = SOURCE_SITES.get(".".join(host.split(".")[-2:]), host)
        sub = host.split(".")[0]
        s["lang"] = sub if s["site"] == "Wikipedia" else i18n.SOURCE_LANG
    return out


def update_event(conn: sqlite3.Connection, user: dict | None, event_id: int, data: dict) -> dict:
    e = get_event(conn, event_id)
    if not can_edit_event(e, user):
        raise InputError("You can't edit that event.")
    f = _fields(data, current=e)
    redate = "repeat" in data and not dates_locked(e)
    if e["moves"] and not redate:
        f |= {"month": e["month"], "day": e["day"], "year": e["year"]}
    if dup := find_duplicate(conn, f, owner_id=e["owner_id"], status=e["status"], skip=e["id"]):
        raise InputError("“{name}” already exists on that day.", name=dup["name"])
    conn.execute(
        """UPDATE events SET name = ?, emoji = ?, month = ?, day = ?, year = ?, scope = ?,
                             also_in = ?, tags = ?, description = ?, url = ?, links = ?,
                             source_lang = ?, updated_at = ?
           WHERE id = ?""",
        (
            f["name"], f["emoji"], f["month"], f["day"], f["year"], f["scope"],
            f["also_in"], f["tags"], f["description"], f["url"], f["links"], f["source_lang"],
            db.iso(db.now()), e["id"],
        ),
    )  # fmt: skip
    if redate and f["on_dates"]:
        set_event_dates(conn, e["id"], f["on_dates"])
    elif redate:
        conn.execute("UPDATE events SET moves = 0 WHERE id = ?", (e["id"],))
        conn.execute("DELETE FROM event_dates WHERE event_id = ?", (e["id"],))
    # An approved event that the owner edits goes back to review: the library stays checked.
    if e["status"] == "public" and not is_admin(user) and e["owner_id"] is not None:
        conn.execute(
            "UPDATE events SET status = 'pending', submitted_at = ? WHERE id = ?",
            (db.iso(db.now()), e["id"]),
        )
    return get_event(conn, e["id"])


def delete_event(conn: sqlite3.Connection, user: dict | None, event_id: int) -> None:
    e = get_event(conn, event_id)
    if not can_edit_event(e, user):
        raise InputError("You can't delete that event.")
    conn.execute("DELETE FROM events WHERE id = ?", (e["id"],))


def submit_event(conn: sqlite3.Connection, user: dict, event_id: int) -> dict:
    """Ask for an event to join the public library (an admin approves it)."""
    e = get_event(conn, event_id)
    if not e or e["owner_id"] != user["id"]:
        raise InputError("No such event.")
    if e["hidden"]:
        raise InputError("This event was taken down and can't be submitted.")
    if e["status"] in ("pending", "public"):
        return e
    conn.execute(
        "UPDATE events SET status = 'pending', submitted_at = ?, review_note = '' WHERE id = ?",
        (db.iso(db.now()), e["id"]),
    )
    return get_event(conn, e["id"])


def withdraw_event(conn: sqlite3.Connection, user: dict, event_id: int) -> dict:
    """Pending -> private, or take a public event back out of the library."""
    e = get_event(conn, event_id)
    if not e or e["owner_id"] != user["id"]:
        raise InputError("No such event.")
    if e["status"] in ("pending", "public"):
        conn.execute("UPDATE events SET status = 'private' WHERE id = ?", (e["id"],))
    return get_event(conn, e["id"])


def review_queue(conn: sqlite3.Connection) -> list[dict]:
    return conn.execute(
        EVENT_SELECT + " WHERE e.status = 'pending' ORDER BY e.submitted_at, e.id"
    ).fetchall()


def review_event(
    conn: sqlite3.Connection, admin: dict | None, event_id: int, approve: bool, note: str = ""
) -> dict:
    e = get_event(conn, event_id)
    if not e:
        raise InputError("No such event.")
    if approve and (
        dup := find_duplicate(
            conn,
            e | {"on_dates": event_dates(conn, e) if e["moves"] else []},
            owner_id=e["owner_id"],
            status="public",
            skip=e["id"],
        )
    ):
        raise InputError(
            "The library already has “{name}” on that day: reject this one.", name=dup["name"]
        )
    conn.execute(
        """UPDATE events SET status = ?, review_note = ?, reviewed_by = ?, reviewed_at = ?
           WHERE id = ?""",
        (
            "public" if approve else "rejected",
            "" if approve else clean_text(note, 300),
            admin["id"] if admin else None,
            db.iso(db.now()),
            e["id"],
        ),
    )
    return get_event(conn, e["id"])


def set_event_hidden(conn: sqlite3.Connection, event_id: int, hidden: bool) -> dict | None:
    conn.execute("UPDATE events SET hidden = ? WHERE id = ?", (int(hidden), event_id))
    return get_event(conn, event_id)


def admin_set_tags(conn: sqlite3.Connection, event_id: int, tags: object, emoji_: str = "") -> None:
    """Curator edit of tags / emoji on a library event without sending it back to review."""
    sets, params = ["tags = ?"], [clean_tags(tags)]
    if emoji_ and (picked := emoji.normalize(emoji_)):
        sets.append("emoji = ?")
        params.append(picked)
    conn.execute(f"UPDATE events SET {', '.join(sets)} WHERE id = ?", [*params, event_id])


def admin_set_description(
    conn: sqlite3.Connection, event_id: int, text: str, *, overwrite: bool = False
) -> bool:
    """Curator edit of a library event's description (LLM cleanup). By default only fills an
    empty one. Returns whether anything was written."""
    text = clean_text(text, DESCRIPTION_MAX)
    if not text:
        return False
    where = "id = ?" if overwrite else "id = ? AND description = ''"
    return (
        conn.execute(f"UPDATE events SET description = ? WHERE {where}", (text, event_id)).rowcount
        > 0
    )


def _event_where(
    user: dict | None,
    *,
    q: str = "",
    tag: str = "",
    scope: str = "",
    month: int = 0,
    day: int = 0,
    year: int | None = None,
    mine: bool = False,
) -> tuple[str, dict] | None:
    """One WHERE clause shared by the list and the calendar-widget counts, so both always
    agree. `year` keeps floating one-off days to that year (NULL year = every year)."""
    where_v, params = _viewer_sql(user)
    where = [where_v]
    if mine:
        if not user:
            return None
        where = ["e.owner_id = :viewer"]
    if tag in TAGS:
        where.append("(' ' || e.tags || ' ') LIKE :tag")
        params["tag"] = f"% {tag} %"
    if scope and scope in COUNTRIES:
        where.append("(' ' || e.scope || ' ' || e.also_in || ' ') LIKE :scope")
        params["scope"] = f"% {scope} %"
    if 1 <= month <= 12:
        where.append("e.month = :month")
        params["month"] = month
    if day:
        where.append("e.day = :day")
        params["day"] = day
    if mine or year is None:
        # Any year's events, a moving one in this year, or the nearest it has a date in.
        where.append(
            "(e.moves = 0 OR e.year = (SELECT d.year FROM event_dates d WHERE d.event_id = e.id"
            " ORDER BY d.year < :year, ABS(d.year - :year) LIMIT 1))"
        )
    else:
        where.append("(e.year IS NULL OR e.year = :year)")
    params["year"] = dates.today().year if year is None else year
    q = clean_text(q, 80)
    if len(q) >= 3:
        where.append("e.id IN (SELECT rowid FROM events_fts WHERE events_fts MATCH :q)")
        params["q"] = '"' + q.replace('"', '""') + '"'
    elif q:
        where.append("e.name LIKE :like")
        params["like"] = f"%{q}%"
    return " AND ".join(where), params


def list_events(
    conn: sqlite3.Connection,
    user: dict | None,
    *,
    q: str = "",
    tag: str = "",
    scope: str = "",
    month: int = 0,
    day: int = 0,
    year: int | None = None,
    mine: bool = False,
    sort: str = "likes",
    limit: int = 60,
    offset: int = 0,
) -> tuple[list[dict], int]:
    """The library: public events plus the viewer's own. Returns (page, total)."""
    built = _event_where(
        user, q=q, tag=tag, scope=scope, month=month, day=day, year=year, mine=mine
    )
    if built is None:
        return [], 0
    clause, params = built
    total = conn.execute(
        "SELECT COUNT(*) AS n FROM occurrences e LEFT JOIN users u ON u.id = e.owner_id"
        f" WHERE {clause}",
        params,
    ).fetchone()["n"]
    rows = conn.execute(
        f"{OCCURRENCE_SELECT} WHERE {clause} ORDER BY {SORTS.get(sort, SORTS['likes'])}"
        " LIMIT :limit OFFSET :offset",
        {**params, "limit": limit, "offset": offset},
    ).fetchall()
    return rows, total


def day_events(
    conn: sqlite3.Connection, user: dict | None, month: int, day: int, year: int | None = None
) -> list[dict]:
    """Everything on one day: library events (this year's floating ones too) plus the
    viewer's own, most liked first."""
    where_v, params = _viewer_sql(user)
    params |= {"month": month, "day": day, "year": year}
    return conn.execute(
        f"""{OCCURRENCE_SELECT} WHERE {where_v} AND e.month = :month AND e.day = :day
            AND (e.year IS NULL OR e.year = :year)
            ORDER BY likes DESC, e.popularity DESC, e.name COLLATE NOCASE""",
        params,
    ).fetchall()


def counts_by_date(
    conn: sqlite3.Connection, user: dict | None, **filters
) -> dict[tuple[int, int], int]:
    """Events per (month, day) under the same filters as `list_events`: the year calendar
    on /events."""
    built = _event_where(user, **filters)
    if built is None:
        return {}
    clause, params = built
    rows = conn.execute(
        f"""SELECT e.month, e.day, COUNT(*) AS n FROM occurrences e
            LEFT JOIN users u ON u.id = e.owner_id WHERE {clause} GROUP BY e.month, e.day""",
        params,
    ).fetchall()
    return {(r["month"], r["day"]): r["n"] for r in rows}


def tag_counts(conn: sqlite3.Connection) -> dict[str, int]:
    out = dict.fromkeys(TAGS, 0)
    for r in conn.execute(
        "SELECT tags FROM events e LEFT JOIN users u ON u.id = e.owner_id"
        " WHERE e.status = 'public' AND e.hidden = 0 AND COALESCE(u.banned, 0) = 0"
    ):
        for t in r["tags"].split():
            if t in out:
                out[t] += 1
    return out


def set_event_like(conn: sqlite3.Connection, user: dict, event_id: int, liked: bool) -> dict:
    e = get_event(conn, event_id)
    if not e or not can_view_event(conn, e, user):
        raise InputError("No such event.")
    if liked:
        conn.execute(
            "INSERT OR IGNORE INTO event_likes (event_id, user_id, created_at) VALUES (?, ?, ?)",
            (e["id"], user["id"], db.iso(db.now())),
        )
    else:
        conn.execute(
            "DELETE FROM event_likes WHERE event_id = ? AND user_id = ?", (e["id"], user["id"])
        )
    return get_event(conn, e["id"])


def liked_event_ids(conn: sqlite3.Connection, user: dict | None, ids: list[int]) -> set[int]:
    if not user or not ids:
        return set()
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT event_id FROM event_likes WHERE user_id = ? AND event_id IN ({marks})",
        [user["id"], *ids],
    ).fetchall()
    return {r["event_id"] for r in rows}


def event_json(e: dict) -> dict:
    return {
        "id": e["id"], "slug": e["slug"], "name": e["name"], "emoji": e["emoji"],
        "month": e["month"], "day": e["day"], "year": e["year"], "scope": e["scope"],
        "countries": countries_of(e), "tags": e["tags"].split(),
        "description": e["description"], "url": e["url"], "links": links_of(e),
        "status": e["status"], "likes": e["likes"],
    }  # fmt: skip


# --------------------------------------------------------------------- calendars

TITLE_MAX = 60
BLURB_MAX = 500
MAX_CALENDARS = 100
MAX_CALENDAR_EVENTS = 2000
VISIBILITIES = ("private", "unlisted", "listed")
INTERNATIONAL_SLUG = "international"
# Calendars that may appear in directories: the front page, /calendars, profiles, the sitemap.
LISTED_SQL = (
    "c.is_public = 1 AND c.hidden = 0 AND COALESCE(u.banned, 0) = 0 AND c.listing = 'listed'"
)

# What kind of calendar a site calendar is, at most one each and never a topic (events have those):
# the filter on /calendars. A new one needs two calendars. Country and name-day calendars get
# theirs by themselves, the others from "tag" in their spec; people's own have none.
CALENDAR_TAGS = ("oftheday", "national", "namedays", "sky")

CALENDAR_SELECT = """
SELECT c.*,
       CASE WHEN c.owner_id IS NOT NULL THEN ''
            WHEN c.country IS NOT NULL THEN 'national'
            WHEN c.slug LIKE 'name-days-%' THEN 'namedays'
            ELSE c.tag END AS shown_tag,
       u.acct AS owner_acct, u.display_name AS owner_name, u.banned AS owner_banned,
       (SELECT COUNT(*) FROM calendar_events ce WHERE ce.calendar_id = c.id) AS event_count,
       (SELECT COUNT(*) FROM calendar_likes l WHERE l.calendar_id = c.id) AS likes
FROM calendars c LEFT JOIN users u ON u.id = c.owner_id
"""


def is_listed(c: dict | None) -> bool:
    return bool(
        c
        and c["is_public"]
        and not c["hidden"]
        and not c["owner_banned"]
        and c["listing"] == "listed"
    )


def calendar_visibility(c: dict) -> str:
    """What the owner chose: private, unlisted (link only) or listed (asked for or approved)."""
    if not c["is_public"]:
        return "private"
    return "listed" if c["listing"] in ("pending", "listed") else "unlisted"


def calendar_url(c: dict) -> str:
    if c["owner_acct"] is None:
        return f"/calendar/{c['slug']}"
    return f"/user/{c['owner_acct']}/calendar/{c['slug']}"


def can_view_calendar(c: dict | None, user: dict | None) -> bool:
    if not c:
        return False
    if user and (c["owner_id"] == user["id"] or is_admin(user)):
        return True
    return bool(c["is_public"]) and not c["hidden"] and not c["owner_banned"]


def can_edit_calendar(c: dict | None, user: dict | None) -> bool:
    if not c or not user:
        return False
    return (
        is_admin(user) if c["owner_id"] is None else c["owner_id"] == user["id"] or is_admin(user)
    )


def get_calendar(conn: sqlite3.Connection, calendar_id: int) -> dict | None:
    """By id, or by the id a site calendar had before it was merged into this one."""
    return conn.execute(
        CALENDAR_SELECT
        + " WHERE c.id = COALESCE((SELECT id FROM calendars WHERE id = :id),"
        + " (SELECT calendar_id FROM calendar_aliases WHERE old_id = :id))",
        {"id": calendar_id},
    ).fetchone()


def get_calendar_by_path(conn: sqlite3.Connection, acct: str | None, slug: str) -> dict | None:
    """By address. A site calendar's former slug finds it too (`calendar_aliases`): compare
    the slug to redirect."""
    if acct is None:
        return conn.execute(
            CALENDAR_SELECT
            + " WHERE c.owner_id IS NULL AND (c.slug = :slug OR c.id = (SELECT calendar_id"
            + " FROM calendar_aliases WHERE slug = :slug)) ORDER BY c.slug != :slug LIMIT 1",
            {"slug": slug},
        ).fetchone()
    return conn.execute(
        CALENDAR_SELECT + " WHERE u.acct = ? AND c.slug = ?", (acct.lower(), slug)
    ).fetchone()


def owned_calendar(conn: sqlite3.Connection, user: dict, calendar_id: int) -> dict:
    c = get_calendar(conn, calendar_id)
    if not can_edit_calendar(c, user):
        raise InputError("No such calendar.")
    return c


def _unique_calendar_slug(conn, owner_id: int | None, base: str, skip_id: int = 0) -> str:
    slug, n = base, 1
    while conn.execute(
        "SELECT 1 FROM calendars WHERE COALESCE(owner_id, 0) = ? AND slug = ? AND id != ?",
        (owner_id or 0, slug, skip_id),
    ).fetchone():
        n += 1
        slug = f"{base}-{n}"
    return slug


def _calendar_meta(title: object, blurb: object, emoji_: object) -> tuple[str, str, str]:
    title = clean_text(title, TITLE_MAX)
    if not title:
        raise InputError("Give the calendar a title.")
    mark = emoji.normalize(emoji_ if isinstance(emoji_, str) else "") or ""
    return title, clean_text(blurb, BLURB_MAX), mark


def _set_visibility(conn: sqlite3.Connection, c: dict, visibility: str) -> None:
    """Apply private/unlisted/listed. Asking to be listed queues the calendar for an admin;
    an approval is kept while the owner keeps asking, a rejection until they ask again."""
    if visibility not in VISIBILITIES:
        visibility = "private"
    listing = c["listing"]
    if visibility == "private":
        listing = "unlisted"
    elif visibility == "unlisted":
        listing = "rejected" if listing == "rejected" else "unlisted"
    elif listing not in ("pending", "listed"):
        conn.execute(
            """UPDATE calendars SET listing = 'pending', listing_note = '',
                                    listing_requested_at = ? WHERE id = ?""",
            (db.iso(db.now()), c["id"]),
        )
        listing = "pending"
    conn.execute(
        "UPDATE calendars SET is_public = ?, listing = ? WHERE id = ?",
        (int(visibility != "private"), listing, c["id"]),
    )


def create_calendar(
    conn: sqlite3.Connection,
    user: dict | None,
    title: object,
    blurb: object = "",
    emoji_: object = "",
    visibility: str = "private",
    source_lang: object = "",
) -> dict:
    title, blurb, mark = _calendar_meta(title, blurb, emoji_)
    lang = _source_lang(source_lang)
    owner = user["id"] if user else None
    if user and not is_admin(user):
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM calendars WHERE owner_id = ?", (user["id"],)
        ).fetchone()["n"]
        if n >= MAX_CALENDARS:
            raise InputError("You have {n} calendars, which is the limit.", n=n)
    slug = _unique_calendar_slug(conn, owner, slugify(title)[:60])
    ts = db.iso(db.now())
    cur = conn.execute(
        """INSERT INTO calendars (owner_id, slug, title, blurb, emoji, source_lang, created_at,
                                  updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (owner, slug, title, blurb, mark, lang, ts, ts),
    )
    c = get_calendar(conn, cur.lastrowid)
    _set_visibility(conn, c, visibility)
    return get_calendar(conn, c["id"])


def update_calendar(
    conn: sqlite3.Connection,
    user: dict,
    calendar_id: int,
    *,
    title: object,
    blurb: object,
    emoji_: object,
    visibility: str,
    source_lang: object = None,
) -> dict:
    """`source_lang` None keeps the calendar's language."""
    c = owned_calendar(conn, user, calendar_id)
    title, blurb, mark = _calendar_meta(title, blurb, emoji_)
    lang = c["source_lang"] if source_lang is None else _source_lang(source_lang)
    slug = c["slug"]
    if title != c["title"] and c["owner_id"] is not None:
        slug = _unique_calendar_slug(conn, c["owner_id"], slugify(title)[:60], c["id"])
    conn.execute(
        """UPDATE calendars SET title = ?, blurb = ?, emoji = ?, slug = ?, source_lang = ?,
                                updated_at = ?
           WHERE id = ?""",
        (title, blurb, mark, slug, lang, db.iso(db.now()), c["id"]),
    )
    _set_visibility(conn, get_calendar(conn, c["id"]), visibility)
    return get_calendar(conn, c["id"])


def delete_calendar(conn: sqlite3.Connection, user: dict, calendar_id: int) -> None:
    c = owned_calendar(conn, user, calendar_id)
    if c["clippings"]:
        raise InputError("Your clippings calendar can't be deleted. Take events out of it instead.")
    conn.execute("DELETE FROM calendars WHERE id = ?", (c["id"],))


def listing_queue(conn: sqlite3.Connection) -> list[dict]:
    """Public calendars waiting for a listing decision, oldest request first."""
    return conn.execute(
        CALENDAR_SELECT
        + """ WHERE c.listing = 'pending' AND c.is_public = 1 AND c.hidden = 0
              AND COALESCE(u.banned, 0) = 0 ORDER BY c.listing_requested_at, c.id"""
    ).fetchall()


def unreviewed_events(conn: sqlite3.Connection, calendar_ids: list[int], per: int = 12) -> dict:
    """Per calendar: the owner's own events that aren't in the library (what a listing review
    is about, as nobody has looked at them), and how many there are."""
    if not calendar_ids:
        return {}
    marks = ",".join("?" * len(calendar_ids))
    rows = conn.execute(
        f"""SELECT ce.calendar_id, e.id, e.slug, e.name, e.emoji, e.status
            FROM calendar_events ce JOIN events e ON e.id = ce.event_id
            JOIN calendars c ON c.id = ce.calendar_id
            WHERE ce.calendar_id IN ({marks}) AND e.status != 'public' AND e.hidden = 0
              AND e.owner_id IS c.owner_id
            ORDER BY ce.calendar_id, e.month, e.day""",
        calendar_ids,
    ).fetchall()
    out: dict[int, dict] = {}
    for r in rows:
        d = out.setdefault(r["calendar_id"], {"items": [], "count": 0})
        d["count"] += 1
        if len(d["items"]) < per:
            d["items"].append(r)
    return out


def review_listing(
    conn: sqlite3.Connection, admin: dict | None, calendar_id: int, approve: bool, note: str = ""
) -> dict:
    c = get_calendar(conn, calendar_id)
    if not c or c["listing"] != "pending" or not c["is_public"]:
        raise InputError("That calendar isn't waiting for a listing review.")
    conn.execute(
        """UPDATE calendars SET listing = ?, listing_note = ?, listing_reviewed_by = ?,
                                listing_reviewed_at = ? WHERE id = ?""",
        (
            "listed" if approve else "rejected",
            "" if approve else clean_text(note, 300),
            admin["id"] if admin else None,
            db.iso(db.now()),
            c["id"],
        ),
    )
    return get_calendar(conn, c["id"])


def set_calendar_hidden(conn: sqlite3.Connection, calendar_id: int, hidden: bool) -> dict | None:
    conn.execute("UPDATE calendars SET hidden = ? WHERE id = ?", (int(hidden), calendar_id))
    return get_calendar(conn, calendar_id)


def user_calendars(conn: sqlite3.Connection, user_id: int, listed_only: bool = False) -> list[dict]:
    """Someone's calendars: their Clippings, then the latest changed first."""
    extra = f" AND {LISTED_SQL}" if listed_only else ""
    return conn.execute(
        CALENDAR_SELECT
        + f" WHERE c.owner_id = ?{extra} ORDER BY c.clippings DESC, c.updated_at DESC",
        (user_id,),
    ).fetchall()


OPEN_SORTS = {
    "likes": "likes DESC, c.updated_at DESC",
    "newest": "c.created_at DESC",
    "events": "event_count DESC, likes DESC",
}


def listed_calendars(
    conn: sqlite3.Connection,
    *,
    sort: str = "likes",
    limit: int = 48,
    offset: int = 0,
    q: str = "",
    tag: str = "",
) -> list[dict]:
    """Calendars anyone may browse; `tag` (CALENDAR_TAGS) keeps one kind."""
    needle = (
        "%" + q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    )
    return conn.execute(
        CALENDAR_SELECT
        + f" WHERE {LISTED_SQL} AND event_count > 0"
        # International Days has its own card above this list; other site-owned sets are listed.
        + f" AND NOT (c.owner_id IS NULL AND c.slug = '{INTERNATIONAL_SLUG}')"
        + " AND LOWER(c.title) LIKE ? ESCAPE '\\'"
        + " AND (? = '' OR shown_tag = ?)"
        + f" ORDER BY {OPEN_SORTS.get(sort, OPEN_SORTS['likes'])} LIMIT ? OFFSET ?",
        (needle, tag, tag, limit, offset),
    ).fetchall()


def international_calendar(conn: sqlite3.Connection) -> dict | None:
    return get_calendar_by_path(conn, None, INTERNATIONAL_SLUG)


# Site calendars are sorted by scope: worldwide events go in International Days, an event
# scoped to one country goes in that country's calendar (`calendars.country`), together with
# the country's public holidays (from its seed/calendars spec, tagged `holiday`). A country
# calendar is made the first time an event needs one.
INTERNATIONAL_TITLE = "International Days"
INTERNATIONAL_BLURB = (
    "Days marked around the world: the UN and international observances, the seasons and the"
    " sky, and the fun days celebrated everywhere."
)
INTERNATIONAL_EMOJI = "🌍"
HOLIDAY_TAG = "holiday"
COUNTRY_EMOJI = {"US": "🗽", "GB": "💂", "CA": "🍁", "IN": "🪷", "AU": "🦘", "DE": "🥨",
                 "JP": "🗾", "IE": "☘", "MX": "🌮", "BR": "⚽", "TH": "🐘"}  # fmt: skip
US_BLURB = (
    "Days marked in the United States: the long tail of national days, from National Pizza Day"
    " to National Pet Day. Nobody rules on these: most were started by a company, a charity or"
    " a fan and caught on."
)


def _country_title(cc: str) -> str:
    """The country's short English name (Babel: "Russia", not "Russian Federation")."""
    from babel import Locale

    return Locale("en").territories.get(cc) or COUNTRIES.get(cc, cc)


def _country_blurb(cc: str) -> str:
    if cc == "US":
        return US_BLURB
    return f"Days marked in {_country_title(cc)}: its public holidays and national days."


def country_calendar(conn: sqlite3.Connection, cc: str) -> dict | None:
    return conn.execute(
        CALENDAR_SELECT + " WHERE c.owner_id IS NULL AND c.country = ?", (cc,)
    ).fetchone()


def country_calendars(conn: sqlite3.Connection) -> list[dict]:
    """Every country calendar that is public, by title."""
    return conn.execute(
        CALENDAR_SELECT
        + " WHERE c.owner_id IS NULL AND c.country IS NOT NULL AND c.is_public = 1"
        + " AND c.hidden = 0 ORDER BY c.title COLLATE NOCASE"
    ).fetchall()


@cache
def _country_by_slug() -> dict[str, str]:
    """Slugified English country name (both spellings) -> code."""
    out = {slugify(name): cc for cc, name in COUNTRIES.items()}
    out.update({slugify(_country_title(cc)): cc for cc in COUNTRIES})
    return out


def _rename_site_calendar(
    conn, c: dict, title: str, blurb: str, country: str | None, slug: str = ""
) -> None:
    """Retitle a site calendar in place (likes, follows and ids stay). Its title/blurb
    translations go: they were of the old text."""
    conn.execute(
        "UPDATE calendars SET slug = ?, title = ?, blurb = ?, country = ?, updated_at = ?"
        " WHERE id = ?",
        (slug or slugify(title)[:60], title, blurb, country, db.iso(db.now()), c["id"]),
    )
    conn.execute(
        "DELETE FROM translations WHERE calendar_id = ? AND field IN ('title', 'blurb')",
        (c["id"],),
    )


def _adopt_legacy_calendars(conn: sqlite3.Connection) -> None:
    """Before 2026-12-22 the site had Official (slug official), US Days (us-days) and
    "<Country> Public Holidays"; turn them into International Days and country calendars."""
    if (c := get_calendar_by_path(conn, None, "official")) and not international_calendar(conn):
        _rename_site_calendar(
            conn, c, INTERNATIONAL_TITLE, INTERNATIONAL_BLURB, None, INTERNATIONAL_SLUG
        )
        conn.execute("UPDATE calendars SET emoji = ? WHERE id = ?", (INTERNATIONAL_EMOJI, c["id"]))
    by_name = _country_by_slug()
    for c in conn.execute(
        CALENDAR_SELECT
        + " WHERE c.owner_id IS NULL AND c.country IS NULL"
        + " AND (c.slug = 'us-days' OR c.slug LIKE '%-public-holidays')"
    ).fetchall():
        cc = "US" if c["slug"] == "us-days" else by_name.get(c["slug"][: -len("-public-holidays")])
        if cc and not country_calendar(conn, cc):
            _rename_site_calendar(conn, c, _country_title(cc), _country_blurb(cc), cc)


def ensure_international(conn: sqlite3.Connection) -> dict:
    _adopt_legacy_calendars(conn)
    c = international_calendar(conn)
    if c is None:
        c = create_calendar(
            conn, None, INTERNATIONAL_TITLE, INTERNATIONAL_BLURB, INTERNATIONAL_EMOJI, "listed"
        )
        conn.execute(
            "UPDATE calendars SET slug = ?, listing = 'listed' WHERE id = ?",
            (INTERNATIONAL_SLUG, c["id"]),
        )
        c = get_calendar(conn, c["id"])
    return c


def ensure_country_calendar(
    conn: sqlite3.Connection, cc: str, title: str = "", blurb: str = "", emoji_: str = ""
) -> dict:
    """The site calendar for a country, made (listed) when missing. A spec's title, blurb
    and emoji win over the defaults."""
    _adopt_legacy_calendars(conn)
    title = title or _country_title(cc)
    blurb = blurb or _country_blurb(cc)
    c = country_calendar(conn, cc)
    if c is None:
        c = create_calendar(conn, None, title, blurb, emoji_ or COUNTRY_EMOJI.get(cc, ""), "listed")
        conn.execute(
            "UPDATE calendars SET country = ?, listing = 'listed' WHERE id = ?", (cc, c["id"])
        )
        c = get_calendar(conn, c["id"])
    return c


# What the site calendars leave out (owner decision 2026-12-22, docs/front-page.md): royal
# and military anniversaries and partisan political days, except a country's official ones
# (its public holidays, tag `holiday`), and religious days from International Days. A
# country's calendar keeps its religious days (they are often its public holidays).
# Remembrance days stay: remembering victims and survivors is worth marking. Excluded events
# stay in the library (and on day pages) and can be added to anyone's own calendar.
# Deliberately coarse; tune it and re-run `ct curate --rebuild`.
EXCLUDE_FROM_SITE_TAGS = {"military", "politics"}
EXCLUDE_FROM_SITE_RE = re.compile(
    r"\b(coronation|jubilee|royal|queen|king|prince|princess|"
    r"trump|biden|republican|democrat|abortion|nra|gun)\b",
    re.I,
)
EXCLUDE_FROM_INTERNATIONAL_TAGS = {"faith"}
EXCLUDE_FROM_INTERNATIONAL_RE = re.compile(
    r"\b(saint|st\.|christ|easter|pentecost|advent|lent|epiphany|ramadan|eid|diwali|"
    r"hanukkah|passover|vesak)\b",
    re.I,
)


def _religious(e: dict) -> bool:
    return bool(
        EXCLUDE_FROM_INTERNATIONAL_TAGS & set(e["tags"].split())
        or EXCLUDE_FROM_INTERNATIONAL_RE.search(e["name"])
    )


# Events created by `ct calendars import` (a curated set such as Astronomy 2027) are public
# library events, but they only belong to their own calendar, not to International Days.
SET_SOURCE = "set"
OFFICIAL_SET_SOURCE = "set-official"  # the same, for sets whose events also go in International


def _absorb_calendars(
    conn: sqlite3.Connection, c: dict | None, title: str, was: list[str]
) -> dict | None:
    """Turn the site calendars at the slugs `was` into `c` (or into a new one called `title`
    when there is no `c`): followers, likes and other people's old links move along. Their
    events are left to the spec import, which drops the ones it doesn't list."""
    for slug in was:
        old = conn.execute(
            CALENDAR_SELECT + " WHERE c.owner_id IS NULL AND c.slug = ?", (slug,)
        ).fetchone()
        if not old or (c and old["id"] == c["id"]):
            continue
        if c is None:
            _rename_site_calendar(conn, old, title, old["blurb"], old["country"])
            c = get_calendar(conn, old["id"])
        else:
            for table in ("calendar_likes", "calendar_subscriptions", "calendar_events"):
                conn.execute(
                    f"UPDATE OR IGNORE {table} SET calendar_id = ? WHERE calendar_id = ?",
                    (c["id"], old["id"]),
                )
            conn.execute(
                "UPDATE calendar_aliases SET calendar_id = ? WHERE calendar_id = ?",
                (c["id"], old["id"]),
            )
            conn.execute("DELETE FROM calendars WHERE id = ?", (old["id"],))
        conn.execute(
            "INSERT OR REPLACE INTO calendar_aliases (slug, old_id, calendar_id) VALUES (?, ?, ?)",
            (slug, old["id"], c["id"]),
        )
    return c


def import_calendar_spec(conn: sqlite3.Connection, spec: dict) -> tuple[dict, int, int]:
    """Sync a curated calendar owned by the site to a spec:
    {"title", "blurb", "emoji", "tag" (CALENDAR_TAGS), "events": [{name, emoji, month, day,
    year?, scope?, tags?, description?, rule?, dates?}]}. A row with `rule` or `dates` moves
    (see moving.py), on one with `year` the event is that year's only. "was": ["astronomy-2027"]
    names site calendars this one takes the place of: the first is renamed when this one doesn't
    exist yet, others are merged into it (`_absorb_calendars`). Events that already exist in the
    library are reused, new ones are public library events with source "set" (kept out of
    International Days unless the spec says "international": true). A spec with "country": "LT"
    fills that country's calendar (its public holidays, tagged `holiday`, which is added to
    reused library events too) and leaves the country's library events in it alone. Idempotent,
    and the spec wins: set events (source set/set-official) take the spec's emoji, and when no
    other calendar holds them its other fields too; events that left the spec are dropped from
    the calendar, and deleted when a set event ends up in no calendar. Library events from other
    sources are never changed or deleted.
    Returns (calendar, new events, added)."""
    title = spec.get("title")
    country = spec.get("country")
    if country is not None and country not in COUNTRIES:
        raise InputError("Unknown country {country}.", country=str(country))
    if spec.get("tag", "") not in ("", *CALENDAR_TAGS):
        raise InputError("Unknown tag {tag}.", tag=str(spec["tag"]))
    if country:
        c = ensure_country_calendar(
            conn, country, str(title or ""), spec.get("blurb", ""), spec.get("emoji", "")
        )
    else:
        c = get_calendar_by_path(conn, None, slugify(str(title))[:60])
    c = _absorb_calendars(conn, c, str(title), spec.get("was", []))
    if not c:
        c = create_calendar(
            conn, None, title, spec.get("blurb", ""), spec.get("emoji", ""), "private"
        )
    created = added = 0
    keep: set[int] = set()
    set_sources = (SET_SOURCE, OFFICIAL_SET_SOURCE)
    for row in spec.get("events", []):
        f = _fields(row, allow_blank_emoji=True)
        dup = find_duplicate(conn, f, owner_id=None, status="public")
        if dup:
            eid = dup["id"]
            src_of = conn.execute(
                "SELECT source, emoji FROM events WHERE id = ?", (eid,)
            ).fetchone()
            if src_of["source"] in set_sources:
                shared = conn.execute(
                    "SELECT 1 FROM calendar_events WHERE event_id = ? AND calendar_id != ?",
                    (eid, c["id"]),
                ).fetchone()
                if not shared:
                    fields = [
                        f[k] for k in ("emoji", "scope", "also_in", "tags", "description", "url")
                    ]
                    conn.execute(
                        "UPDATE events SET emoji = ?, scope = ?, also_in = ?, tags = ?,"
                        " description = ?, url = ?, updated_at = ? WHERE id = ? AND (emoji, scope,"
                        " also_in, tags, description, url) IS NOT (?, ?, ?, ?, ?, ?)",
                        (*fields, db.iso(db.now()), eid, *fields),
                    )
                elif f["emoji"] != src_of["emoji"]:
                    conn.execute("UPDATE events SET emoji = ? WHERE id = ?", (f["emoji"], eid))
            if HOLIDAY_TAG in f["tags"].split():
                # a public holiday is one wherever it is used, even a library event's
                tags = conn.execute("SELECT tags FROM events WHERE id = ?", (eid,)).fetchone()
                if HOLIDAY_TAG not in tags["tags"].split():
                    conn.execute(
                        "UPDATE events SET tags = ? WHERE id = ?",
                        (clean_tags(f"{HOLIDAY_TAG} {tags['tags']}"), eid),
                    )
        else:
            src = OFFICIAL_SET_SOURCE if spec.get("international") else SET_SOURCE
            eid = create_event(conn, None, row, source=src, status="public")["id"]
            created += 1
        if "rule" in row or "dates" in row:
            set_event_dates(conn, eid, moving.dates_for(row))
        keep.add(eid)
        added += conn.execute(
            "INSERT OR IGNORE INTO calendar_events (calendar_id, event_id, created_at)"
            " VALUES (?, ?, ?)",
            (c["id"], eid, db.iso(db.now())),
        ).rowcount
    for r in conn.execute(
        "SELECT ce.event_id, e.source, e.scope, e.also_in FROM calendar_events ce"
        " JOIN events e ON e.id = ce.event_id WHERE ce.calendar_id = ?",
        (c["id"],),
    ).fetchall():
        if r["event_id"] in keep:
            continue
        if country and country in countries_of(r) and r["source"] not in set_sources:
            continue  # the country's library events, put there by fill_site_calendars
        conn.execute(
            "DELETE FROM calendar_events WHERE calendar_id = ? AND event_id = ?",
            (c["id"], r["event_id"]),
        )
        if (
            r["source"] in set_sources
            and not conn.execute(
                "SELECT 1 FROM calendar_events WHERE event_id = ?", (r["event_id"],)
            ).fetchone()
        ):
            conn.execute("DELETE FROM events WHERE id = ?", (r["event_id"],))
    if spec.get("international") or country:
        fill_site_calendars(conn)
    meta = _calendar_meta(title, spec.get("blurb", ""), spec.get("emoji", ""))
    conn.execute(
        "UPDATE calendars SET blurb = ?, emoji = ?, tag = ?, is_public = 1, listing = 'listed'"
        " WHERE id = ?",
        (*meta[1:], spec.get("tag", ""), c["id"]),
    )
    if country and meta[0] != c["title"]:
        conn.execute(
            "UPDATE calendars SET title = ?, slug = ? WHERE id = ?",
            (meta[0], slugify(meta[0])[:60], c["id"]),
        )
    _touch_calendar(conn, c["id"])
    return get_calendar(conn, c["id"]), created, added


def _site_pick(conn: sqlite3.Connection) -> list[dict]:
    """The library events that may go in a site calendar (see fill_site_calendars)."""
    return conn.execute(
        EVENT_SELECT
        + " WHERE e.status = 'public' AND e.hidden = 0 AND e.emoji != '' AND e.source != ?",
        (SET_SOURCE,),
    ).fetchall()


def _military_or_political(e: dict) -> bool:
    return bool(
        EXCLUDE_FROM_SITE_TAGS & set(e["tags"].split()) or EXCLUDE_FROM_SITE_RE.search(e["name"])
    )


def fill_site_calendars(conn: sqlite3.Connection, rebuild: bool = False) -> dict[str, int]:
    """Sort the library into International Days (worldwide events) and the country
    calendars (an event of several countries goes in each), making calendars as needed.
    Country events still in International move to their country with their emoji override. `rebuild`
    first empties International. Returns {calendar slug: events added or moved in}."""
    intl = ensure_international(conn)
    if rebuild:
        conn.execute("DELETE FROM calendar_events WHERE calendar_id = ?", (intl["id"],))
    added: dict[str, int] = {}
    touched: set[int] = set()
    now = db.iso(db.now())
    for r in conn.execute(
        "SELECT ce.event_id, e.scope FROM calendar_events ce JOIN events e ON e.id = ce.event_id"
        " WHERE ce.calendar_id = ? AND e.scope != ?",
        (intl["id"], WORLDWIDE),
    ).fetchall():
        if r["scope"] not in COUNTRIES:
            continue
        home = ensure_country_calendar(conn, r["scope"])
        conn.execute(
            "UPDATE OR IGNORE calendar_events SET calendar_id = ? WHERE calendar_id = ?"
            " AND event_id = ?",
            (home["id"], intl["id"], r["event_id"]),
        )
        conn.execute(  # already in both: drop the International copy
            "DELETE FROM calendar_events WHERE calendar_id = ? AND event_id = ?",
            (intl["id"], r["event_id"]),
        )
        touched |= {intl["id"], home["id"]}
        added[home["slug"]] = added.get(home["slug"], 0) + 1
    for e in conn.execute(
        EVENT_SELECT.replace(
            "FROM events e", "FROM calendar_events ce JOIN events e ON e.id = ce.event_id", 1
        )
        + " WHERE ce.calendar_id = ?",
        (intl["id"],),
    ).fetchall():
        if _religious(e):  # International never holds religious days, even added by hand
            conn.execute(
                "DELETE FROM calendar_events WHERE calendar_id = ? AND event_id = ?",
                (intl["id"], e["id"]),
            )
            touched.add(intl["id"])
    homes: dict[str, dict] = {}
    for e in _site_pick(conn):
        official = HOLIDAY_TAG in e["tags"].split()
        if e["scope"] == WORLDWIDE:
            if _religious(e) or _military_or_political(e):
                continue  # religious days are only in country calendars
            into = [intl]
        else:
            if _military_or_political(e) and not official:
                continue  # a country's military/political days only when they are holidays
            into = []
            for cc in countries_of(e):
                if cc in COUNTRIES:
                    homes[cc] = homes.get(cc) or ensure_country_calendar(conn, cc)
                    into.append(homes[cc])
        for home in into:
            n = conn.execute(
                "INSERT OR IGNORE INTO calendar_events (calendar_id, event_id, created_at)"
                " VALUES (?, ?, ?)",
                (home["id"], e["id"], now),
            ).rowcount
            if n:
                added[home["slug"]] = added.get(home["slug"], 0) + n
                touched.add(home["id"])
    for cid in touched:
        _touch_calendar(conn, cid)
    return added


def _by_date(e: dict, name: str | None = None) -> tuple:
    """Sort key. `name` is the stored one, if the event shows another by now (a translation)."""
    return (e["month"], e["day"], -e["likes"], -e["popularity"], (name or e["name"]).lower())


def calendar_events(
    conn: sqlite3.Connection, calendar_id: int, years: tuple[int, ...] | None = None
) -> list[dict]:
    """Events in a calendar in date order, each with the calendar's emoji applied. With
    `years`, the ones that fall in those years, dated: a moving event is there once per date.
    Without, everything in the calendar once."""
    rows = calendar_rows(conn, calendar_id)
    if years is not None:
        rows = in_years(rows, calendar_dates(conn, calendar_id, years), years)
    return sorted(rows, key=_by_date)


def calendar_rows(conn: sqlite3.Connection, calendar_id: int) -> list[dict]:
    """Everything in a calendar once, in no order, each with the calendar's emoji applied."""
    rows = conn.execute(
        """SELECT e.*, u.acct AS owner_acct, u.banned AS owner_banned,
                  (SELECT COUNT(*) FROM event_likes l WHERE l.event_id = e.id) AS likes,
                  ce.emoji AS emoji_override
           FROM calendar_events ce JOIN events e ON e.id = ce.event_id
           LEFT JOIN users u ON u.id = e.owner_id
           WHERE ce.calendar_id = ?""",
        (calendar_id,),
    ).fetchall()
    for r in rows:
        r["shown_emoji"] = r["emoji_override"] or r["emoji"]
    return rows


def calendar_dates(
    conn: sqlite3.Connection, calendar_id: int, years: tuple[int, ...]
) -> dict[int, list[dict]]:
    """The dates of a calendar's moving events in those years, by event id."""
    when: dict[int, list[dict]] = {}
    for d in conn.execute(
        "SELECT d.* FROM calendar_events ce JOIN event_dates d ON d.event_id = ce.event_id"
        " WHERE ce.calendar_id = ? AND d.year IN (SELECT value FROM json_each(?))"
        " ORDER BY d.year, d.month, d.day",
        (calendar_id, json.dumps(years)),
    ):
        at = {"year": d["year"], "month": d["month"], "day": d["day"]}
        when.setdefault(d["event_id"], []).append(at)
    return when


def in_years(rows: list[dict], when: dict[int, list[dict]], years: tuple[int, ...]) -> list[dict]:
    """The `calendar_rows` that fall in those years, a moving event once per date in `when`."""
    plain = [r for r in rows if not r["moves"] and (r["year"] is None or r["year"] in years)]
    return plain + [r | at for r in rows if r["moves"] for at in when.get(r["id"], [])]


_shared_rows = memo.Memo(16)  # up to ~5 MB each, for the largest name-day calendars


@dataclass(slots=True)
class CalendarYear:
    """A calendar's events in one year, in date order and translated, shared by every request
    for its page (`calendar_year`). `html` is their list as rendered, by interface language."""

    events: list[dict]
    html: dict[str, Markup] = field(default_factory=dict)

    def keep(self, ui_lang: str, html: Markup) -> Markup:
        self.html[ui_lang] = html
        return html


_shared_years = memo.Memo(128)  # mostly the html, up to ~0.6 MB each


def calendar_year(
    conn: sqlite3.Connection, calendar_id: int, year: int, lang: str, writes: int
) -> CalendarYear:
    """`calendar_events` for one year in `lang`, remembered (see `memo`; `writes` is from
    before `conn` was opened). Read-only: copy an event before changing it. The events are kept
    once per language and not per year, as only the moving ones differ."""
    db_path = str(settings.db_path)

    def load_rows() -> tuple[list[dict], dict[int, str]]:
        rows = calendar_rows(conn, calendar_id)
        stored = {r["id"]: r["name"] for r in rows}  # the order is by these in every language
        return translate_events(conn, rows, lang), stored

    def load() -> CalendarYear:
        rows, stored = _shared_rows.get((db_path, calendar_id, lang), writes, load_rows)
        when = calendar_dates(conn, calendar_id, (year,))
        events = in_years(rows, when, (year,))
        return CalendarYear(sorted(events, key=lambda e: _by_date(e, stored[e["id"]])))

    return _shared_years.get((db_path, calendar_id, year, lang), writes, load)


def calendar_years(conn: sqlite3.Connection, calendar_id: int) -> tuple[int, ...]:
    """The years a calendar has dated events for (moving ones, eclipses), in order."""
    return tuple(
        r["year"]
        for r in conn.execute(
            """SELECT e.year FROM calendar_events ce JOIN events e ON e.id = ce.event_id
               WHERE ce.calendar_id = :c AND e.year IS NOT NULL
               UNION SELECT d.year FROM calendar_events ce
               JOIN event_dates d ON d.event_id = ce.event_id WHERE ce.calendar_id = :c
               ORDER BY 1""",
            {"c": calendar_id},
        )
    )


def calendar_event_ids(conn: sqlite3.Connection, calendar_ids: list[int]) -> dict[int, set[int]]:
    out: dict[int, set[int]] = {i: set() for i in calendar_ids}
    if calendar_ids:
        marks = ",".join("?" * len(calendar_ids))
        for r in conn.execute(
            f"SELECT calendar_id, event_id FROM calendar_events WHERE calendar_id IN ({marks})",
            calendar_ids,
        ):
            out[r["calendar_id"]].add(r["event_id"])
    return out


def events_in_calendar(conn: sqlite3.Connection, calendar_id: int, ids: list[int]) -> set[int]:
    """Which of these events the calendar holds."""
    rows = conn.execute(
        "SELECT event_id FROM calendar_events WHERE calendar_id = ?"
        " AND event_id IN (SELECT value FROM json_each(?))",
        (calendar_id, json.dumps(ids)),
    ).fetchall()
    return {r["event_id"] for r in rows}


def _touch_calendar(conn: sqlite3.Connection, calendar_id: int) -> None:
    conn.execute(
        "UPDATE calendars SET updated_at = ? WHERE id = ?", (db.iso(db.now()), calendar_id)
    )


def add_calendar_events(
    conn: sqlite3.Connection, user: dict, calendar_id: int, event_ids: object
) -> int:
    """Add library events and the user's own to a calendar. Returns how many were new.
    Putting the owner's own non-library events into a *listed* calendar sends it back to
    review, because nobody has looked at those."""
    c = owned_calendar(conn, user, calendar_id)
    ids = (
        [i for i in dict.fromkeys(event_ids) if isinstance(i, int)]
        if isinstance(event_ids, list)
        else []
    )
    have = conn.execute(
        "SELECT COUNT(*) AS n FROM calendar_events WHERE calendar_id = ?", (c["id"],)
    ).fetchone()["n"]
    added = unreviewed = 0
    for eid in ids:
        e = get_event(conn, eid)
        if not can_use_event(e, user):
            continue
        if have + added >= MAX_CALENDAR_EVENTS:
            raise InputError("A calendar holds at most {n} events.", n=MAX_CALENDAR_EVENTS)
        cur = conn.execute(
            "INSERT OR IGNORE INTO calendar_events (calendar_id, event_id, created_at)"
            " VALUES (?, ?, ?)",
            (c["id"], eid, db.iso(db.now())),
        )
        if cur.rowcount:
            added += 1
            unreviewed += e["status"] != "public"
    if added:
        _touch_calendar(conn, c["id"])
        if unreviewed and c["listing"] == "listed" and c["owner_id"] is not None:
            conn.execute(
                "UPDATE calendars SET listing = 'pending', listing_requested_at = ? WHERE id = ?",
                (db.iso(db.now()), c["id"]),
            )
    return added


def remove_calendar_events(
    conn: sqlite3.Connection, user: dict, calendar_id: int, event_ids: object
) -> int:
    c = owned_calendar(conn, user, calendar_id)
    ids = [i for i in event_ids if isinstance(i, int)] if isinstance(event_ids, list) else []
    n = 0
    for eid in ids:
        n += conn.execute(
            "DELETE FROM calendar_events WHERE calendar_id = ? AND event_id = ?", (c["id"], eid)
        ).rowcount
    if n:
        _touch_calendar(conn, c["id"])
    return n


def clippings_calendar(conn: sqlite3.Connection, user: dict | None) -> dict | None:
    """The person's Clippings, the calendar the Clip button fills; None until their first clip."""
    if not user:
        return None
    return conn.execute(
        CALENDAR_SELECT + " WHERE c.owner_id = ? AND c.clippings = 1", (user["id"],)
    ).fetchone()


def _create_clippings(conn: sqlite3.Connection, user: dict, title: str, lang: str) -> dict:
    """Private, and followed so that clips show on My today. Not held to MAX_CALENDARS:
    everyone gets this one."""
    ts = db.iso(db.now())
    cur = conn.execute(
        """INSERT INTO calendars (owner_id, slug, title, emoji, source_lang, clippings,
                                  created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, 1, ?, ?)""",
        (
            user["id"], _unique_calendar_slug(conn, user["id"], "clippings"),
            clean_text(title, TITLE_MAX), emoji.normalize("✂") or "", _source_lang(lang), ts, ts,
        ),
    )  # fmt: skip
    try:
        set_subscription(conn, user, cur.lastrowid, True)
    except InputError:
        pass  # follows as many as they can: the clip matters more
    return get_calendar(conn, cur.lastrowid)


CLIPPINGS_ID = 0  # how the clip menu, form and API name the Clippings, which may not exist yet


def clip_id(c: dict) -> int:
    return CLIPPINGS_ID if c["clippings"] else c["id"]


def _clip_calendar(conn: sqlite3.Connection, user: dict, cid: int | None) -> dict | None:
    """The person's own calendar `cid` (a `clip_id`); None: the one they last clipped into,
    at first their Clippings. Returns None for Clippings that aren't there yet."""
    if cid is None:
        last = conn.execute(
            CALENDAR_SELECT + " WHERE c.owner_id = ? AND c.clipped_at IS NOT NULL"
            " ORDER BY c.clipped_at DESC, c.clippings DESC LIMIT 1",
            (user["id"],),
        ).fetchone()
        return last or clippings_calendar(conn, user)
    if cid == CLIPPINGS_ID:
        return clippings_calendar(conn, user)
    c = get_calendar(conn, cid)
    if not c or c["owner_id"] != user["id"]:  # an admin may edit others', but clips to their own
        raise InputError("No such calendar.")
    return c


def set_clip(
    conn: sqlite3.Connection,
    user: dict,
    event_id: int,
    on: bool,
    calendar_id: int | None = None,
    *,
    title: str = "Clippings",
    lang: str = i18n.SOURCE_LANG,
) -> dict | None:
    """Put an event into one of the person's calendars, or take it out. `calendar_id` is a
    `clip_id`; None is the calendar last clipped into. The first clip into Clippings makes that
    calendar, called `title` (written in `lang`). Returns the calendar; None if there is none
    yet and nothing to take out."""
    c = _clip_calendar(conn, user, calendar_id)
    if not on:
        if c:
            remove_calendar_events(conn, user, c["id"], [event_id])
        return c
    if not can_use_event(get_event(conn, event_id), user):
        raise InputError("No such event.")
    c = c or _create_clippings(conn, user, title, lang)
    add_calendar_events(conn, user, c["id"], [event_id])
    # to the microsecond: two clips in a second still have an order
    stamp = db.now().isoformat(timespec="microseconds")
    conn.execute("UPDATE calendars SET clipped_at = ? WHERE id = ?", (stamp, c["id"]))
    return c


def clipped_events(
    conn: sqlite3.Connection, user: dict | None, ids: list[int]
) -> dict[int, list[int]]:
    """Which of these events are in calendars of the viewer's, and in which (`clip_id`s)."""
    out: dict[int, list[int]] = {}
    if not user or not ids:
        return out
    for r in conn.execute(
        "SELECT ce.event_id, c.id, c.clippings FROM calendar_events ce"
        " JOIN calendars c ON c.id = ce.calendar_id"
        " WHERE c.owner_id = ? AND ce.event_id IN (SELECT value FROM json_each(?))"
        " ORDER BY c.clippings DESC, c.id",
        (user["id"], json.dumps(ids)),
    ):
        out.setdefault(r["event_id"], []).append(clip_id(r))
    return out


def clip_choices(conn: sqlite3.Connection, user: dict | None, calendars: list[dict]) -> dict | None:
    """For someone with more calendars (`calendars`, all of theirs) than Clippings: what the
    clip menu lists, Clippings first even before it exists (its title then None), and the
    `target` a plain Clip goes to. None: Clip has one place to go, so no menu."""
    if not user or all(c["clippings"] for c in calendars):
        return None
    choices = [{"id": clip_id(c), "title": c["title"], "emoji": c["emoji"]} for c in calendars]
    if not calendars[0]["clippings"]:
        choices.insert(0, {"id": CLIPPINGS_ID, "title": None, "emoji": "✂"})
    c = _clip_calendar(conn, user, None)
    return {"choices": choices, "target": c["title"] if c else None}


def set_calendar_emoji(
    conn: sqlite3.Connection, user: dict, calendar_id: int, event_id: int, emoji_: object
) -> str:
    """Override an event's key emoji inside one calendar ('' clears the override)."""
    c = owned_calendar(conn, user, calendar_id)
    mark = ""
    if emoji_:
        mark = emoji.normalize(emoji_ if isinstance(emoji_, str) else "") or ""
        if not mark:
            raise InputError("Pick an emoji the Pebble can draw.")
    cur = conn.execute(
        "UPDATE calendar_events SET emoji = ? WHERE calendar_id = ? AND event_id = ?",
        (mark, c["id"], event_id),
    )
    if not cur.rowcount:
        raise InputError("That event isn't in this calendar.")
    _touch_calendar(conn, c["id"])
    return mark


def clone_calendar(conn: sqlite3.Connection, user: dict, calendar_id: int) -> tuple[dict, int]:
    """Copy a visible calendar into the user's own. Events the user can't use (someone else's
    private ones) are skipped, so private events don't spread by cloning.
    Returns (copy, skipped)."""
    src = get_calendar(conn, calendar_id)
    if not can_view_calendar(src, user):
        raise InputError("No such calendar.")
    new = create_calendar(
        conn, user, f"{src['title']} (copy)"[:TITLE_MAX], src["blurb"], src["emoji"]
    )
    skipped = 0
    for e in calendar_events(conn, src["id"]):
        if can_use_event(e, user):
            conn.execute(
                "INSERT INTO calendar_events (calendar_id, event_id, emoji, created_at)"
                " VALUES (?, ?, ?, ?)",
                (new["id"], e["id"], e["emoji_override"], db.iso(db.now())),
            )
        else:
            skipped += 1
    return get_calendar(conn, new["id"]), skipped


def set_calendar_like(conn: sqlite3.Connection, user: dict, calendar_id: int, liked: bool) -> dict:
    c = get_calendar(conn, calendar_id)
    if not can_view_calendar(c, user):
        raise InputError("No such calendar.")
    if liked:
        conn.execute(
            "INSERT OR IGNORE INTO calendar_likes (calendar_id, user_id, created_at)"
            " VALUES (?, ?, ?)",
            (c["id"], user["id"], db.iso(db.now())),
        )
    else:
        conn.execute(
            "DELETE FROM calendar_likes WHERE calendar_id = ? AND user_id = ?",
            (c["id"], user["id"]),
        )
    return get_calendar(conn, c["id"])


def liked_calendar_ids(conn: sqlite3.Connection, user: dict | None, ids: list[int]) -> set[int]:
    if not user or not ids:
        return set()
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT calendar_id FROM calendar_likes WHERE user_id = ? AND calendar_id IN ({marks})",
        [user["id"], *ids],
    ).fetchall()
    return {r["calendar_id"] for r in rows}


def cover_events(conn: sqlite3.Connection, calendar_ids: list[int], per: int = 8) -> dict:
    """A few emoji per calendar for the cards."""
    out: dict[int, list[str]] = {i: [] for i in calendar_ids}
    for cid in calendar_ids:
        for r in conn.execute(
            """SELECT COALESCE(NULLIF(ce.emoji, ''), e.emoji) AS emoji FROM calendar_events ce
               JOIN events e ON e.id = ce.event_id WHERE ce.calendar_id = ? AND e.hidden = 0
               ORDER BY (SELECT COUNT(*) FROM event_likes l WHERE l.event_id = e.id) DESC, e.id
               LIMIT ?""",
            (cid, per),
        ):
            if r["emoji"]:
                out[cid].append(r["emoji"])
    return out


def event_calendars(conn: sqlite3.Connection, event_ids: list[int], lang: str) -> dict[int, dict]:
    """The one public calendar to name on each event's card: the most specific listed one (the
    fewest events, then the most liked), and International Days only when it is the sole
    home. An event can be in many calendars; a card has room for one name."""
    if not event_ids:
        return {}
    rows = conn.execute(
        CALENDAR_SELECT.replace(
            "FROM calendars c", ", ce.event_id AS for_event FROM calendars c", 1
        )
        + " JOIN calendar_events ce ON ce.calendar_id = c.id"
        + " WHERE ce.event_id IN (SELECT value FROM json_each(?))"
        + f" AND (({LISTED_SQL}) OR (c.owner_id IS NULL AND c.is_public = 1 AND c.hidden = 0))",
        (json.dumps(sorted(set(event_ids))),),
    ).fetchall()
    best: dict[int, dict] = {}
    for r in rows:
        rank = (
            r["owner_id"] is None and r["slug"] == INTERNATIONAL_SLUG,
            r["event_count"],
            -r["likes"],
            r["id"],
        )
        if r["for_event"] not in best or rank < best[r["for_event"]][0]:
            best[r["for_event"]] = (rank, r)
    unique = {r["id"]: r for _, r in best.values()}
    translate_calendars(conn, list(unique.values()), lang)
    return {eid: unique[r["id"]] for eid, (_, r) in best.items()}


def export_payload(
    conn: sqlite3.Connection,
    c: dict,
    *,
    year: int | None = None,
    full: bool = False,
    lang: str = i18n.SOURCE_LANG,
) -> dict:
    """The JSON a watch loads. Short keys because it lands in phone localStorage:
    n name, e emoji, s scope, y year (moving and one-year days only), d description (full=1 only).
    Events of other years are left out; this year's and next year's dated ones are in.
    Names and descriptions are in `lang` where a translation exists (`translate_events`)."""
    year = year or dates.today().year
    days: dict[str, list[dict]] = {}
    events = calendar_events(conn, c["id"], (year, year + 1))
    translate_events(conn, events, lang)
    (c,) = translate_calendars(conn, [dict(c)], lang)
    for e in events:
        if e["hidden"] or e["owner_banned"] or not (e["shown_emoji"] or e["name"]):
            continue
        item = {"n": e["name"], "e": e["shown_emoji"], "s": e["scope"]}
        if e["year"] is not None:
            item["y"] = e["year"]
        if full and e["description"]:
            item["d"] = e["description"]
        days.setdefault(dates.key(e["month"], e["day"]), []).append(item)
    out = {
        "v": 2,
        "calendar": c["slug"],
        "name": c["title"],
        "generated": db.iso(db.now()),
        "days": days,
    }
    if lang != i18n.SOURCE_LANG:
        out["lang"] = lang
    return out


TODAY_MAX_CALENDARS = 50
MAX_SUBSCRIPTIONS = TODAY_MAX_CALENDARS


def can_subscribe_calendar(c: dict | None, user: dict | None) -> bool:
    """May `user` subscribe to this calendar (and see it on /mytoday)? Their own, or one
    anyone with the link can see. Stricter than `can_view_calendar`: an admin doesn't get
    others' private ones."""
    if not c or not user:
        return False
    if c["owner_id"] == user["id"]:
        return True
    return bool(c["is_public"]) and not c["hidden"] and not c["owner_banned"]


def set_subscription(conn: sqlite3.Connection, user: dict, calendar_id: int, on: bool) -> dict:
    c = get_calendar(conn, calendar_id)
    if not can_subscribe_calendar(c, user):
        raise InputError("No such calendar.")
    if on:
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM calendar_subscriptions WHERE user_id = ?", (user["id"],)
        ).fetchone()["n"]
        if n >= MAX_SUBSCRIPTIONS:
            raise InputError("You can follow up to {n} calendars.", n=MAX_SUBSCRIPTIONS)
        conn.execute(
            "INSERT OR IGNORE INTO calendar_subscriptions (user_id, calendar_id, created_at)"
            " VALUES (?, ?, ?)",
            (user["id"], c["id"], db.iso(db.now())),
        )
    else:
        conn.execute(
            "DELETE FROM calendar_subscriptions WHERE user_id = ? AND calendar_id = ?",
            (user["id"], c["id"]),
        )
    return c


def subscribed_calendars(conn: sqlite3.Connection, user: dict) -> list[dict]:
    """The calendars `user` subscribed to, oldest first, minus any that went private
    or were taken down since (the row stays, so they come back if it is undone)."""
    rows = conn.execute(
        CALENDAR_SELECT + " JOIN calendar_subscriptions s ON s.calendar_id = c.id"
        " WHERE s.user_id = ? ORDER BY s.created_at, c.id",
        (user["id"],),
    ).fetchall()
    return [c for c in rows if can_subscribe_calendar(c, user)]


def today_events(
    conn: sqlite3.Connection, calendars: list[dict], day: date, lang: str = i18n.SOURCE_LANG
) -> list[dict]:
    """One day's events across some calendars (My today and `/today.json`).

    An event in several of the calendars is listed once, with every calendar's id in
    `calendars`, and takes the emoji of the first calendar that holds it. Order: the calendars'
    order, then likes, then name. Same event rules as the export: hidden events and banned
    owners' are out, a floating event only on its own year. Names and descriptions are in `lang`
    where translated (approved, then machine, then the source text); the order stays the source
    one, so it doesn't change between languages."""
    ids = [c["id"] for c in calendars]
    rank = {cid: i for i, cid in enumerate(ids)}
    events: dict[int, dict] = {}
    if ids:
        marks = ",".join("?" * len(ids))
        rows = conn.execute(
            f"""SELECT e.*, ce.calendar_id, ce.emoji AS emoji_override,
                      (SELECT COUNT(*) FROM event_likes l WHERE l.event_id = e.id) AS likes
               FROM calendar_events ce JOIN occurrences e ON e.id = ce.event_id
               LEFT JOIN users u ON u.id = e.owner_id
               WHERE ce.calendar_id IN ({marks}) AND e.month = ? AND e.day = ?
                 AND (e.year IS NULL OR e.year = ?)
                 AND e.hidden = 0 AND COALESCE(u.banned, 0) = 0""",
            [*ids, day.month, day.day, day.year],
        ).fetchall()
        rows.sort(
            key=lambda r: (rank[r["calendar_id"]], -r["likes"], -r["popularity"], r["name"].lower())
        )
        translate_events(conn, rows, lang)
        for r in rows:
            if r["id"] in events:
                events[r["id"]]["calendars"].append(r["calendar_id"])
                continue
            r["shown_emoji"] = r["emoji_override"] or r["emoji"]
            events[r["id"]] = r | {"calendars": [r["calendar_id"]]}
    return list(events.values())


def today_payload(
    conn: sqlite3.Connection, calendars: list[dict], day: date, lang: str = i18n.SOURCE_LANG
) -> dict:
    """`today_events` for a phone widget (`/today.json`): readable keys (unlike the watch export)
    and absolute links, since a widget opens them. Calendar names are in `lang` too."""
    calendars = translate_calendars(conn, [dict(c) for c in calendars], lang)
    key = dates.key(day.month, day.day)
    return {
        "v": 1,
        "lang": lang,
        "date": day.isoformat(),
        "label": dates.label(day.month, day.day),
        "url": settings.url("/" + key),
        "calendars": [
            {
                "id": c["id"],
                "name": c["title"],
                "emoji": c["emoji"],
                "url": settings.url(calendar_url(c)),
            }
            for c in calendars
        ],
        "events": [
            {
                "id": e["id"],
                "name": e["name"],
                "emoji": e["shown_emoji"],
                "scope": e["scope"],
                "description": e["description"],
                "url": settings.url(event_url(e)),
                "calendars": e["calendars"],
            }
            for e in today_events(conn, calendars, day, lang)
        ],
    }


# ----------------------------------------------------------------- translations
# Event and calendar text in other languages (`translations` table, schema v5). The source
# text stays on the row in its `source_lang`; a reader asks for one language and gets, per
# field, the approved translation, else the machine one, else the source text. Proposals
# (status 'proposed') are stored here too but never shown until a reviewer approves them.

TRANSLATABLE = {"event": ("name", "description"), "calendar": ("title", "blurb")}
TRANSLATION_STATUSES = ("machine", "proposed", "approved", "rejected")
# Translations may run longer than the source (German, Finnish): half again the source limit.
TRANSLATION_MAX = {
    "name": NAME_MAX * 3 // 2,
    "description": DESCRIPTION_MAX * 3 // 2,
    "title": TITLE_MAX * 3 // 2,
    "blurb": BLURB_MAX * 3 // 2,
}
# The table's partial indexes cover exactly these rows; keep the SQL text identical to
# theirs so sqlite can use them.
_SHOWN_SQL = "status IN ('approved', 'machine')"


def source_hash(text: str) -> str:
    """Fingerprint of a source text, stored with each translation to spot stale ones."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def save_translation(
    conn: sqlite3.Connection,
    *,
    field: str,
    lang: str,
    text: object,
    status: str,
    event_id: int | None = None,
    calendar_id: int | None = None,
    origin: str = "",
    author_id: int | None = None,
    token_id: int | None = None,
    reviewed_by: int | None = None,
) -> dict:
    """Store one translated field of one event or calendar.

    `machine` and `approved` rows are one per (target, lang, field): saving again replaces
    the text. `proposed` rows are added beside any others. Permission checks are the
    caller's (importers and scripts run as the site; the proposal routes come later).
    """
    if (event_id is None) == (calendar_id is None):
        raise ValueError("give exactly one of event_id, calendar_id")
    kind = "event" if event_id is not None else "calendar"
    if field not in TRANSLATABLE[kind]:
        raise InputError(
            "A {kind} has no field {field} to translate.", kind=kind, field=repr(field)
        )
    if status not in ("machine", "proposed", "approved"):
        raise InputError("A translation is saved as machine, proposed or approved.")
    code = i18n.normalize_lang(lang)
    target = get_event(conn, event_id) if kind == "event" else get_calendar(conn, calendar_id)
    if target is None:
        raise InputError("No such event." if kind == "event" else "No such calendar.")
    if not code:
        raise InputError("That language isn't supported.")
    if code == target["source_lang"]:
        raise InputError("That is the language the text is written in.")
    clean = clean_text(text, TRANSLATION_MAX[field])
    if not clean:
        raise InputError("The translation is empty.")
    column = "event_id" if kind == "event" else "calendar_id"
    target_id = target["id"]
    ts = db.iso(db.now())
    reviewed_at = ts if reviewed_by is not None else None
    row = (
        conn.execute(
            # the IN repeats the partial index's WHERE, or sqlite scans the whole language
            f"SELECT id FROM translations WHERE {column} = ? AND lang = ? AND field = ?"
            " AND status = ? AND status IN ('approved', 'machine')",
            (target_id, code, field, status),
        ).fetchone()
        if status in ("machine", "approved")
        else None
    )
    fingerprint = source_hash(target[field])
    if row:
        conn.execute(
            """UPDATE translations SET text = ?, origin = ?, author_id = ?, token_id = ?,
                      source_hash = ?, reviewed_by = ?, reviewed_at = ?, updated_at = ?
               WHERE id = ?""",
            (clean, origin, author_id, token_id, fingerprint, reviewed_by, reviewed_at, ts,
             row["id"]),
        )  # fmt: skip
        tid = row["id"]
    else:
        tid = conn.execute(
            f"""INSERT INTO translations ({column}, field, lang, text, status, origin,
                       author_id, token_id, source_hash, reviewed_by, reviewed_at,
                       created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (target_id, field, code, clean, status, origin, author_id, token_id, fingerprint,
             reviewed_by, reviewed_at, ts, ts),
        ).lastrowid  # fmt: skip
    return conn.execute("SELECT * FROM translations WHERE id = ?", (tid,)).fetchone()


def _apply_translations(
    conn: sqlite3.Connection, rows: list[dict], lang: str, kind: str
) -> list[dict]:
    fields = TRANSLATABLE[kind]
    column = "event_id" if kind == "event" else "calendar_id"
    for r in rows:
        r["lang"] = r.get("source_lang", i18n.SOURCE_LANG)
    ids = sorted({r["id"] for r in rows if r["lang"] != lang})
    if not ids:  # the source language, or every row is already written in `lang`
        return rows
    # A machine row written for an older source text is wrong now (the source was edited), so
    # it is skipped until it is translated again (`ct translate export` and `import`). An
    # approved row is kept: a person checked it and most edits are typo fixes; the review queue
    # flags it for a re-check.
    current = {(r["id"], f): source_hash(r[f]) for r in rows if r["lang"] != lang for f in fields}
    best: dict[tuple[int, str], tuple[str, str]] = {}
    for t in conn.execute(
        f"""SELECT {column} AS target, field, text, status, source_hash FROM translations
            WHERE {column} IN (SELECT value FROM json_each(?)) AND lang = ?
              AND {column} IS NOT NULL AND {_SHOWN_SQL}""",
        (json.dumps(ids), lang),
    ):
        key = (t["target"], t["field"])
        if t["status"] == "machine" and t["source_hash"] != current.get(key):
            continue
        if key not in best or t["status"] == "approved":
            best[key] = (t["text"], t["status"])
    for r in rows:
        for f in fields:
            if (r["id"], f) in best:
                r[f] = best[(r["id"], f)][0]
                r.setdefault("translated", {})[f] = lang
        if r.get("translated"):
            r["lang"] = lang
    return rows


# "National" says something in these names: a country's own day, or a set phrase.
KEEP_NATIONAL_RE = re.compile(
    r"National (?:(?:Day|Holiday)(?: \(|$)|Day of (?:Catalonia|the People's Republic)"
    r"|Salvation\b|Anthem\b|Geographic\b|Park\b)",
    re.I,
)


def shown_name(event: dict) -> str:
    """The name to show for a library event: "National Pizza Day" is "Pizza Day", since its
    country is shown beside it. The stored name keeps "National": seeds, translations, drawings
    and duplicates are matched by it."""
    name = event["name"]
    if event["status"] != "public" or not name.startswith("National "):
        return name
    country = COUNTRIES.get(event["scope"], "")
    if KEEP_NATIONAL_RE.match(name) or (country and name.endswith(f"Day of {country}")):
        return name
    name = re.sub(r"^(?:National )+", "", name)
    return name[0].upper() + name[1:]


def translate_events(conn: sqlite3.Connection, events: list[dict], lang: str) -> list[dict]:
    """Show events in `lang`: per field (name, description), the approved translation, else
    the machine one, else the source text. Changes the dicts in place and returns the list;
    `e["lang"]` becomes `lang` when any field was translated, and `e["translated"]`
    maps each translated field to `lang` (templates mark those with `lang_attrs`). One query
    for the whole list, whatever its length; none when every event is already in `lang`.
    Names left in English lose a needless "National" (`shown_name`)."""
    _apply_translations(conn, events, lang, "event")
    for e in events:
        if "name" not in e.get("translated", {}):
            e["name"] = shown_name(e)
    return events


def translate_calendars(conn: sqlite3.Connection, calendars: list[dict], lang: str) -> list[dict]:
    """`translate_events` for calendar titles and blurbs."""
    return _apply_translations(conn, calendars, lang, "calendar")


def import_translations(conn: sqlite3.Connection, rows: list[dict]) -> dict[str, list]:
    """Load translations from a trusted source (seed/translations/*.json) as approved.

    Each row: {name, month, day, year, field, lang, text, origin}; the event is the public
    library event with that name and date, as `ct calendar import` finds it. An approved
    translation from somewhere else (a person, or another source) is kept: only rows whose
    origin has the same source family (the part before ':') are replaced. Returns lists of
    rows by outcome: saved, same (already there), kept, missing (no such event), unsupported
    (a language the site isn't offered in, see config.LANGUAGES; the seed files hold more).
    """
    out: dict[str, list] = {"saved": [], "same": [], "kept": [], "missing": [], "unsupported": []}
    for r in rows:
        code = i18n.normalize_lang(r["lang"])
        if not code or code == i18n.SOURCE_LANG:
            out["unsupported"].append(r)
            continue
        dup = find_duplicate(conn, {**r, "year": r.get("year")}, owner_id=None, status="public")
        if not dup:
            out["missing"].append(r)
            continue
        have = conn.execute(
            "SELECT text, origin FROM translations WHERE event_id = ? AND lang = ? AND field = ?"
            " AND status = 'approved'",
            (dup["id"], i18n.normalize_lang(r["lang"]), r["field"]),
        ).fetchone()
        family = r["origin"].split(":")[0]
        if have and have["origin"].split(":")[0] != family:
            out["kept"].append(r)
            continue
        if have and have["text"] == clean_text(r["text"], TRANSLATION_MAX[r["field"]]):
            out["same"].append(r)
            continue
        save_translation(
            conn, event_id=dup["id"], field=r["field"], lang=r["lang"], text=r["text"],
            status="approved", origin=r["origin"],
        )  # fmt: skip
        out["saved"].append(r)
    return out


def translated_langs(conn: sqlite3.Connection) -> set[str]:
    """Languages with at least one translation that readers see (approved or machine).
    Only these get language URLs in hreflang and are open to search engines."""
    rows = conn.execute(
        "SELECT DISTINCT lang FROM translations WHERE status IN ('approved', 'machine')"
    ).fetchall()
    return {
        r["lang"] for r in rows if r["lang"] in i18n.LANGUAGES and r["lang"] != i18n.SOURCE_LANG
    }


def set_user_lang(conn: sqlite3.Connection, user_id: int, lang: str | None) -> None:
    """Save the content language a person picked; None (or anything unsupported) means
    automatic again (cookie, then Accept-Language)."""
    lang = lang if lang in i18n.LANGUAGES else None
    conn.execute("UPDATE users SET lang = ? WHERE id = ?", (lang, user_id))


# --------------------------------------------------------- translation proposals
# Phase 4 of the i18n roadmap. A signed-in person (or, later, their access token) proposes a
# translation of an event's name and fact, or a calendar's title and blurb. A proposal is a
# `proposed` row on the original event or calendar, never on a copy, and nobody sees it until
# it is reviewed. Who reviews:
#   - admins, from /admin/translations: site-owned events and calendars (owner NULL) and
#     every library event (status public), whoever submitted it, because the library is
#     checked: the same reason an owner's edit of a library event goes back to review;
#   - otherwise the owner, from /my/translations (admins may as well).
# A proposer who could review it (an owner translating their own event, an admin) or who
# uses a trusted token (an admin's own) is approved on the spot; the hook for that is
# `auto_approves_translation`.
# Approving promotes the proposal row itself to `approved`, replacing any older approved row,
# so the author and token stay attached to the text that is shown.

MAX_OPEN_PROPOSALS = 500  # per author, still waiting for review
PROPOSABLE_STATUSES = ("approved", "proposed", "rejected")  # a repeat of these is refused


def translation_target(conn: sqlite3.Connection, kind: str, target_id: int) -> dict | None:
    if kind == "event":
        return get_event(conn, target_id)
    if kind == "calendar":
        return get_calendar(conn, target_id)
    return None


def _target_of(conn: sqlite3.Connection, t: dict) -> tuple[str, dict | None]:
    if t["event_id"] is not None:
        return "event", get_event(conn, t["event_id"])
    return "calendar", get_calendar(conn, t["calendar_id"])


def translation_reviewer(target: dict, kind: str) -> str:
    """'admin' or 'owner': whose queue a proposal on this event or calendar lands in."""
    if target["owner_id"] is None or (kind == "event" and target["status"] == "public"):
        return "admin"
    return "owner"


def can_review_translation(target: dict | None, kind: str, user: dict | None) -> bool:
    if not target or not user:
        return False
    if is_admin(user):
        return True
    return translation_reviewer(target, kind) == "owner" and target["owner_id"] == user["id"]


def auto_approves_translation(target: dict, kind: str, user: dict) -> bool:
    """Whether what `user` proposes is approved at once. Access tokens act as their owner but
    never as an admin (`is_admin` 0); a token whose trust is 'trusted' (only an admin can
    make one) approves anything it proposes."""
    return can_review_translation(target, kind, user) or user.get("trust") == "trusted"


def can_propose_translation(conn: sqlite3.Connection, kind: str, target: dict | None, user) -> bool:
    if not target or not user:
        return False
    if kind == "event":
        return can_view_event(conn, target, user)
    return can_view_calendar(target, user)


def proposals_today(conn: sqlite3.Connection, user_id: int) -> int:
    since = db.now().strftime("%Y-%m-%dT00:00:00Z")
    return conn.execute(
        "SELECT COUNT(*) AS n FROM translations WHERE author_id = ? AND created_at >= ?"
        " AND status IN ('proposed', 'approved', 'rejected')",
        (user_id, since),
    ).fetchone()["n"]


def _open_proposals(conn: sqlite3.Connection, user_id: int) -> int:
    return conn.execute(
        "SELECT COUNT(*) AS n FROM translations WHERE author_id = ? AND status = 'proposed'",
        (user_id,),
    ).fetchone()["n"]


def propose_translation(
    conn: sqlite3.Connection,
    user: dict | None,
    *,
    kind: str,
    target_id: int,
    lang: object,
    texts: dict,
    origin: str = "web",
) -> list[dict]:
    """Propose translations of one event's or calendar's fields in one language.

    `texts` maps field -> text (event: name, description; calendar: title, blurb). Empty
    texts, fields the source leaves empty, and repeats of an approved, waiting or rejected
    text are skipped. `user` may be a token viewer (PR #16): its `token_id` is stored and a
    trusted token approves at once. Returns the rows written, each `proposed`, or `approved`
    when the proposer may approve. Raises InputError when nothing could be proposed.
    """
    if kind not in TRANSLATABLE:
        raise InputError("Only events and calendars can be translated.")
    target = translation_target(conn, kind, target_id)
    if not can_propose_translation(conn, kind, target, user):
        raise InputError("No such event." if kind == "event" else "No such calendar.")
    code = i18n.normalize_lang(lang)
    if not code:
        raise InputError("That language isn't supported.")
    if code == target["source_lang"]:
        raise InputError("That is the language the text is written in.")
    fields = TRANSLATABLE[kind]
    if not isinstance(texts, dict) or set(texts) - set(fields):
        raise InputError(
            "A {kind} has only {fields} to translate.", kind=kind, fields=" and ".join(fields)
        )
    column = "event_id" if kind == "event" else "calendar_id"
    todo: list[tuple[str, str]] = []
    for f in fields:
        clean = clean_text(texts.get(f), TRANSLATION_MAX[f])
        if not clean or not target[f]:
            continue
        seen = conn.execute(
            f"SELECT 1 FROM translations WHERE {column} = ? AND lang = ? AND field = ?"
            f" AND text = ? AND status IN {PROPOSABLE_STATUSES}",
            (target["id"], code, f, clean),
        ).fetchone()
        if not seen:
            todo.append((f, clean))
    if not todo:
        raise InputError("Nothing new to propose: that text is already there or was declined.")
    auto = auto_approves_translation(target, kind, user)
    if not (auto or is_admin(user)):
        if proposals_today(conn, user["id"]) + len(todo) > settings.translations_per_day:
            raise InputError("That's today's limit for translations. Come back tomorrow!")
        if _open_proposals(conn, user["id"]) + len(todo) > MAX_OPEN_PROPOSALS:
            raise InputError(
                "You have {n} translations waiting for review, which is the limit. More can go in"
                " once some are reviewed.",
                n=MAX_OPEN_PROPOSALS,
            )
    rows = []
    for f, clean in todo:
        row = save_translation(
            conn,
            field=f,
            lang=code,
            text=clean,
            status="proposed",
            origin=origin,
            author_id=user["id"],
            token_id=user.get("token_id"),
            **{column: target["id"]},
        )
        if auto:
            row = _approve(conn, row, user["id"])
        rows.append(row)
    return rows


def _approve(conn: sqlite3.Connection, t: dict, reviewer_id: int, text: object = None) -> dict:
    new_text = t["text"]
    if text is not None:
        new_text = clean_text(text, TRANSLATION_MAX[t["field"]])
        if not new_text:
            raise InputError("The translation is empty.")
    column = "event_id" if t["event_id"] is not None else "calendar_id"
    conn.execute(
        f"DELETE FROM translations WHERE {column} = ? AND lang = ? AND field = ?"
        " AND status = 'approved' AND id != ?",
        (t[column], t["lang"], t["field"], t["id"]),
    )
    ts = db.iso(db.now())
    conn.execute(
        """UPDATE translations SET status = 'approved', text = ?, reviewed_by = ?,
                  reviewed_at = ?, updated_at = ? WHERE id = ?""",
        (new_text, reviewer_id, ts, ts, t["id"]),
    )
    return conn.execute("SELECT * FROM translations WHERE id = ?", (t["id"],)).fetchone()


def review_translation(
    conn: sqlite3.Connection,
    user: dict | None,
    translation_id: int,
    approve: bool,
    text: object = None,
) -> dict:
    """Approve (optionally with the reviewer's corrected `text`) or reject one proposal.
    Approved replaces the previous approved text and beats the machine one; rejected is kept,
    so the same text can't be proposed again."""
    t = conn.execute("SELECT * FROM translations WHERE id = ?", (translation_id,)).fetchone()
    if not t or t["status"] != "proposed":
        raise InputError("That translation is no longer waiting for review.")
    kind, target = _target_of(conn, t)
    if not can_review_translation(target, kind, user):
        raise InputError("You can't review that translation.")
    if approve:
        return _approve(conn, t, user["id"], text)
    ts = db.iso(db.now())
    conn.execute(
        """UPDATE translations SET status = 'rejected', reviewed_by = ?, reviewed_at = ?,
                  updated_at = ? WHERE id = ?""",
        (user["id"], ts, ts, t["id"]),
    )
    return conn.execute("SELECT * FROM translations WHERE id = ?", (t["id"],)).fetchone()


def withdraw_translation(conn: sqlite3.Connection, user: dict, translation_id: int) -> None:
    """The author takes back a proposal that nobody has reviewed yet."""
    n = conn.execute(
        "DELETE FROM translations WHERE id = ? AND author_id = ? AND status = 'proposed'",
        (translation_id, user["id"]),
    ).rowcount
    if not n:
        raise InputError("That translation is no longer waiting for review.")


_PROPOSAL_SELECT = """
    SELECT t.*, a.acct AS author_acct,
           e.slug AS e_slug, e.emoji AS e_emoji, e.name AS e_name,
           e.description AS e_description, e.month AS e_month, e.day AS e_day,
           c.slug AS c_slug, c.emoji AS c_emoji, c.title AS c_title, c.blurb AS c_blurb,
           co.acct AS c_owner_acct
    FROM translations t
    LEFT JOIN users a ON a.id = t.author_id
    LEFT JOIN events e ON e.id = t.event_id
    LEFT JOIN calendars c ON c.id = t.calendar_id
    LEFT JOIN users co ON co.id = c.owner_id
"""


def _queue_where(user: dict, as_admin: bool) -> tuple[str, dict]:
    if as_admin:
        return (
            "((t.event_id IS NOT NULL AND (e.owner_id IS NULL OR e.status = 'public'))"
            " OR (t.calendar_id IS NOT NULL AND c.owner_id IS NULL))",
            {},
        )
    return (
        "((t.event_id IS NOT NULL AND e.owner_id = :uid AND e.status != 'public')"
        " OR (t.calendar_id IS NOT NULL AND c.owner_id = :uid))",
        {"uid": user["id"]},
    )


def _decorate_proposals(conn: sqlite3.Connection, rows: list[dict]) -> list[dict]:
    """Add what a reviewer needs: the target's label and URL, the source text, the text shown
    now in that language, and whether the source changed since the proposal was written."""
    events = sorted({r["event_id"] for r in rows if r["event_id"] is not None})
    cals = sorted({r["calendar_id"] for r in rows if r["calendar_id"] is not None})
    shown: dict[tuple[str, int, str, str], tuple[str, str]] = {}
    if events or cals:
        for s in conn.execute(
            """SELECT event_id, calendar_id, lang, field, text, status FROM translations
               WHERE status IN ('approved', 'machine')
                 AND (event_id IN (SELECT value FROM json_each(?))
                      OR calendar_id IN (SELECT value FROM json_each(?)))""",
            (json.dumps(events), json.dumps(cals)),
        ):
            kind = "event" if s["event_id"] is not None else "calendar"
            key = (kind, s["event_id"] or s["calendar_id"], s["lang"], s["field"])
            if key not in shown or s["status"] == "approved":
                shown[key] = (s["text"], s["status"])
    for r in rows:
        if r["event_id"] is not None:
            r["kind"], tid = "event", r["event_id"]
            r["target_label"] = r["e_name"]
            r["target_emoji"] = r["e_emoji"]
            r["target_url"] = f"/e/{r['e_slug']}"
            r["source_text"] = r[f"e_{r['field']}"]
        else:
            r["kind"], tid = "calendar", r["calendar_id"]
            r["target_label"] = r["c_title"]
            r["target_emoji"] = r["c_emoji"]
            r["target_url"] = calendar_url({"owner_acct": r["c_owner_acct"], "slug": r["c_slug"]})
            r["source_text"] = r[f"c_{r['field']}"]
        current = shown.get((r["kind"], tid, r["lang"], r["field"]))
        r["current_text"], r["current_status"] = current or ("", "")
        r["stale"] = r["source_hash"] != source_hash(r["source_text"] or "")
    return rows


def translation_queue(
    conn: sqlite3.Connection,
    user: dict,
    *,
    as_admin: bool = False,
    lang: str | None = None,
    limit: int = 200,
) -> list[dict]:
    """Proposals waiting for `user`: on their own events and calendars, or with
    `as_admin`, on site-owned ones and library events. Oldest first; authors who were
    banned are left out."""
    where, params = _queue_where(user, as_admin)
    sql = _PROPOSAL_SELECT + f" WHERE t.status = 'proposed' AND {where}"
    sql += " AND COALESCE(a.banned, 0) = 0"
    if lang:
        sql += " AND t.lang = :lang"
        params["lang"] = lang
    sql += " ORDER BY t.created_at, t.id LIMIT :limit"
    params["limit"] = limit
    return _decorate_proposals(conn, conn.execute(sql, params).fetchall())


def translation_queue_count(conn: sqlite3.Connection, user: dict, *, as_admin: bool) -> dict:
    """Waiting proposals per language, for the queue's filter."""
    where, params = _queue_where(user, as_admin)
    rows = conn.execute(
        "SELECT t.lang, COUNT(*) AS n FROM translations t"
        " LEFT JOIN users a ON a.id = t.author_id"
        " LEFT JOIN events e ON e.id = t.event_id"
        " LEFT JOIN calendars c ON c.id = t.calendar_id"
        f" WHERE t.status = 'proposed' AND {where} AND COALESCE(a.banned, 0) = 0"
        " GROUP BY t.lang ORDER BY t.lang",
        params,
    ).fetchall()
    return {r["lang"]: r["n"] for r in rows}


def my_proposals(conn: sqlite3.Connection, user: dict, limit: int = 100) -> list[dict]:
    """What `user` proposed, newest first, with how each was decided."""
    rows = conn.execute(
        _PROPOSAL_SELECT + " WHERE t.author_id = ? AND t.status != 'machine'"
        " ORDER BY t.created_at DESC, t.id DESC LIMIT ?",
        (user["id"], limit),
    ).fetchall()
    return _decorate_proposals(conn, rows)


def translation_langs(conn: sqlite3.Connection, kind: str, target_id: int) -> list[str]:
    """Languages an event or calendar can be shown in (an approved or machine text)."""
    column = "event_id" if kind == "event" else "calendar_id"
    return [
        r["lang"]
        for r in conn.execute(
            f"SELECT DISTINCT lang FROM translations WHERE {column} = ? AND {_SHOWN_SQL}"
            " ORDER BY lang",
            (target_id,),
        )
    ]


def target_translations(
    conn: sqlite3.Connection, kind: str, target_id: int, lang: str, author_id: int | None
) -> dict:
    """For the propose form: per field the approved and machine text in `lang`, and the
    viewer's own proposals still waiting."""
    column = "event_id" if kind == "event" else "calendar_id"
    out: dict[str, dict] = {
        f: {"approved": "", "machine": "", "mine": []} for f in TRANSLATABLE[kind]
    }
    for t in conn.execute(
        f"SELECT field, text, status, author_id FROM translations WHERE {column} = ? AND lang = ?"
        " ORDER BY created_at",
        (target_id, lang),
    ):
        slot = out.get(t["field"])
        if slot is None:
            continue
        if t["status"] in ("approved", "machine"):
            slot[t["status"]] = t["text"]
        elif t["status"] == "proposed" and author_id is not None and t["author_id"] == author_id:
            slot["mine"].append(t["text"])
    return out


# ------------------------------------------------------------------ watch links

WATCH_LINK_TTL = timedelta(minutes=15)
MAX_WATCH_LINKS = 10
# The kinds of device that link to an account. `app` is what the person taps in, `noun` what
# the page calls the thing being linked.
LINK_DEVICES = {
    "watch": {"name": "Pebble watch", "noun": "watch", "app": "Pebble app", "icon": "⌚"},
    "android": {
        "name": "Android phone",
        "noun": "phone",
        "app": "Celebrate Today app",
        "icon": "📱",
    },
}
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O/1/I/L to misread


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_watch_link(conn: sqlite3.Connection, device: str = "watch") -> dict:
    """A code for the browser step and the secret token the device keeps. The token is
    useless until someone logged in confirms the code (`confirm_watch_link`). An unknown
    `device` counts as a watch."""
    device = device if device in LINK_DEVICES else "watch"
    now = db.now()
    conn.execute(
        "DELETE FROM watch_links WHERE user_id IS NULL AND created_at < ?",
        (db.iso(now - WATCH_LINK_TTL),),
    )
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO watch_links (code, token_hash, created_at, device) VALUES (?, ?, ?, ?)",
        (code, _token_hash(token), db.iso(now), device),
    )
    return {"code": code, "token": token, "expires_in": int(WATCH_LINK_TTL.total_seconds())}


def _clean_code(code: str) -> str:
    return "".join(c for c in (code or "").upper() if c in CODE_ALPHABET)[:8]


def watch_link_status(conn: sqlite3.Connection, code: str) -> str:
    row = conn.execute("SELECT * FROM watch_links WHERE code = ?", (_clean_code(code),)).fetchone()
    if not row:
        return "unknown"
    if row["user_id"]:
        return "linked"
    expires = db.parse_iso(row["created_at"]) + WATCH_LINK_TTL
    return "expired" if db.now() > expires else "pending"


def watch_link_device(conn: sqlite3.Connection, code: str) -> dict:
    """The `LINK_DEVICES` entry for the device that started `code` (a watch when unknown)."""
    row = conn.execute(
        "SELECT device FROM watch_links WHERE code = ?", (_clean_code(code),)
    ).fetchone()
    return LINK_DEVICES.get(row["device"] if row else "watch", LINK_DEVICES["watch"])


def confirm_watch_link(conn: sqlite3.Connection, user: dict, code: str) -> None:
    if watch_link_status(conn, code) != "pending":
        raise InputError("That code is wrong or has expired. Open the settings on the phone again.")
    n = conn.execute(
        "SELECT COUNT(*) AS n FROM watch_links WHERE user_id = ?", (user["id"],)
    ).fetchone()["n"]
    if n >= MAX_WATCH_LINKS:
        raise InputError("You have too many linked devices. Remove one first.")
    conn.execute(
        "UPDATE watch_links SET user_id = ?, linked_at = ? WHERE code = ?",
        (user["id"], db.iso(db.now()), _clean_code(code)),
    )


def user_for_watch_token(conn: sqlite3.Connection, token: str) -> dict | None:
    """The account a watch token belongs to, as a minimal viewer (never an admin: a token can
    only read its owner's calendars)."""
    if not token or len(token) > 100:
        return None
    row = conn.execute(
        "SELECT w.id, u.id AS uid, u.acct, u.lang FROM watch_links w"
        " JOIN users u ON u.id = w.user_id"
        " WHERE w.token_hash = ? AND u.banned = 0",
        (_token_hash(token),),
    ).fetchone()
    if not row:
        return None
    return {
        "id": row["uid"],
        "acct": row["acct"],
        "lang": row["lang"],  # a linked device reads in its owner's language unless it asks
        "is_admin": 0,
        "banned": 0,
        "link_id": row["id"],
    }


def touch_watch_link(conn: sqlite3.Connection, link_id: int) -> None:
    conn.execute(
        "UPDATE watch_links SET last_used_at = ? WHERE id = ?", (db.iso(db.now()), link_id)
    )


def user_watch_links(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    return conn.execute(
        "SELECT id, linked_at, last_used_at, device FROM watch_links WHERE user_id = ?"
        " ORDER BY linked_at DESC",
        (user_id,),
    ).fetchall()


def revoke_watch_link(conn: sqlite3.Connection, user: dict, link_id: int) -> None:
    conn.execute("DELETE FROM watch_links WHERE id = ? AND user_id = ?", (link_id, user["id"]))


# ---------------------------------------------------------------- access tokens
# Personal access tokens for scripts and AI agents (/api/v1 and the MCP endpoint at /mcp).
# They read what their owner could read when logged in, but never as an admin.

TOKEN_PREFIX = "ctp_"
TOKEN_NAME_MAX = 60
MAX_ACCESS_TOKENS = 10
TOKEN_TRUST = ("standard", "trusted")
TOKEN_RATE_DEFAULT = 60  # requests per minute
TOKEN_RATE_MAX = 600  # what an admin may set; everyone else gets the default
TOKEN_TOUCH_EVERY = timedelta(minutes=5)  # how stale last_used_at may get (saves writes)


def user_access_tokens(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    return conn.execute(
        "SELECT id, name, prefix, trust, rate_limit, created_at, last_used_at"
        " FROM access_tokens WHERE user_id = ? ORDER BY created_at DESC, id DESC",
        (user_id,),
    ).fetchall()


def create_access_token(
    conn: sqlite3.Connection,
    user: dict,
    name: object,
    trust: str = "standard",
    rate_limit: object = None,
) -> tuple[dict, str]:
    """A new token for `user`. Returns (row, token); the token itself is shown once and only
    its hash is kept. Only admins may make a trusted token or pick the rate limit."""
    name = clean_text(name, TOKEN_NAME_MAX)
    if not name:
        raise InputError("Give the token a name, so you can tell it apart later.")
    if trust not in TOKEN_TRUST:
        raise InputError("Unknown trust level.")
    if trust == "trusted" and not is_admin(user):
        raise InputError("Only admins can make a trusted token.")
    rate = TOKEN_RATE_DEFAULT
    if rate_limit not in (None, "") and is_admin(user):
        try:
            rate = int(str(rate_limit))
        except ValueError:
            raise InputError("The rate limit must be a whole number.") from None
        if not 1 <= rate <= TOKEN_RATE_MAX:
            raise InputError(
                "The rate limit must be between 1 and {max} a minute.", max=TOKEN_RATE_MAX
            )
    n = conn.execute(
        "SELECT COUNT(*) AS n FROM access_tokens WHERE user_id = ?", (user["id"],)
    ).fetchone()["n"]
    if n >= MAX_ACCESS_TOKENS:
        raise InputError("You can have at most {n} tokens. Revoke one first.", n=MAX_ACCESS_TOKENS)
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    cur = conn.execute(
        "INSERT INTO access_tokens (user_id, name, prefix, token_hash, trust, rate_limit,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (user["id"], name, token[:12], _token_hash(token), trust, rate, db.iso(db.now())),
    )
    row = conn.execute(
        "SELECT id, name, prefix, trust, rate_limit, created_at, last_used_at"
        " FROM access_tokens WHERE id = ?",
        (cur.lastrowid,),
    ).fetchone()
    return row, token


def revoke_access_token(conn: sqlite3.Connection, user: dict, token_id: int) -> None:
    conn.execute("DELETE FROM access_tokens WHERE id = ? AND user_id = ?", (token_id, user["id"]))


def user_for_access_token(conn: sqlite3.Connection, token: str) -> dict | None:
    """The account a token belongs to, as a minimal viewer: never an admin, so it reads what
    the owner sees logged in minus admin powers. `trust` counts as trusted only while the
    owner is still an admin."""
    if not token or not token.startswith(TOKEN_PREFIX) or len(token) > 100:
        return None
    row = conn.execute(
        "SELECT t.id, t.name, t.trust, t.rate_limit, t.last_used_at, u.id AS uid, u.acct,"
        " u.is_admin FROM access_tokens t JOIN users u ON u.id = t.user_id"
        " WHERE t.token_hash = ? AND u.banned = 0",
        (_token_hash(token),),
    ).fetchone()
    if not row:
        return None
    trust = "trusted" if row["trust"] == "trusted" and row["is_admin"] else "standard"
    return {
        "id": row["uid"],
        "acct": row["acct"],
        "is_admin": 0,
        "banned": 0,
        "token_id": row["id"],
        "token_name": row["name"],
        "trust": trust,
        "rate_limit": row["rate_limit"],
        "last_used_at": row["last_used_at"],
    }


def access_token_needs_touch(viewer: dict) -> bool:
    last = db.parse_iso(viewer.get("last_used_at"))
    return last is None or db.now() - last >= TOKEN_TOUCH_EVERY


def token_actor(conn: sqlite3.Connection, viewer: dict) -> tuple[dict, bool]:
    """Who a token's write acts as, and whether it is trusted. A trusted token (only an
    admin's, and only while they stay admin) acts as its owner, the admin; any other token
    acts as its viewer, which is never an admin."""
    if viewer.get("trust") == "trusted":
        owner = get_user(conn, viewer["id"])
        if is_admin(owner) and not owner["banned"]:
            return {**owner, "token_id": viewer.get("token_id"), "trust": "trusted"}, True
    return viewer, False


def propose_event(conn: sqlite3.Connection, viewer: dict, data: dict) -> dict:
    """A new event from a token, submitted to the public library: it waits in the admin
    review queue, or joins the library at once from a trusted token. The event is the token
    owner's, like one they made on the site."""
    actor, trusted = token_actor(conn, viewer)
    e = create_event(conn, actor, data)
    e = submit_event(conn, actor, e["id"])
    if trusted:
        e = review_event(conn, actor, e["id"], True)
    return e


def shown_translations(conn: sqlite3.Connection, kind: str, target_id: int) -> dict:
    """{lang: {field: {"text", "status"}}} with the text each language shows now: approved
    beats machine."""
    column = "event_id" if kind == "event" else "calendar_id"
    out: dict[str, dict] = {}
    for t in conn.execute(
        f"SELECT lang, field, text, status FROM translations WHERE {column} = ?"
        f" AND status IN ('approved', 'machine') ORDER BY lang, field",
        (target_id,),
    ):
        have = out.setdefault(t["lang"], {}).get(t["field"])
        if have is None or t["status"] == "approved":
            out[t["lang"]][t["field"]] = {"text": t["text"], "status": t["status"]}
    return out


def approved_event_ids(conn: sqlite3.Connection, ids: list[int], lang: str) -> set[int]:
    """Of these events, the ones whose name has an approved translation in `lang`."""
    return {
        r["event_id"]
        for r in conn.execute(
            "SELECT DISTINCT event_id FROM translations WHERE lang = ? AND field = 'name'"
            " AND status = 'approved' AND event_id IN (SELECT value FROM json_each(?))",
            (lang, json.dumps(ids)),
        )
    }


def touch_access_token(conn: sqlite3.Connection, token_id: int) -> None:
    conn.execute(
        "UPDATE access_tokens SET last_used_at = ? WHERE id = ?", (db.iso(db.now()), token_id)
    )


# ----------------------------------------------------------------------- claims

CLAIM_KINDS = {
    "copyright": "Copyright infringement",
    "trademark": "Trademark infringement",
    "abuse": "Abusive or illegal content",
    "other": "Something else",
}
CLAIMS_PER_IP_PER_DAY = 5
OPEN_CLAIMS_CAP = 500  # stop accepting (and say so) rather than fill the disk
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")


def ip_hash(ip: str) -> str:
    return hmac.new(settings.session_secret, ip.encode(), hashlib.sha256).hexdigest()[:24]


def submit_claim(conn: sqlite3.Connection, form: dict, ip: str, user: dict | None) -> dict:
    kind = form.get("kind") if form.get("kind") in CLAIM_KINDS else ""
    name = clean_text(form.get("name"), 120)
    email = clean_text(form.get("email"), 254)
    org = clean_text(form.get("organization"), 160)
    target = clean_text(form.get("target_url"), 500)
    original = clean_text(form.get("original_url"), 500)
    desc = form.get("description") if isinstance(form.get("description"), str) else ""
    desc = "\n".join(clean_text(line, 4000) for line in desc.splitlines()).strip()[:4000]
    errors = []
    if not kind:
        errors.append("Pick what kind of claim this is.")
    if not name:
        errors.append("Your name is required.")
    if not EMAIL_RE.match(email):
        errors.append("A valid email address is required so we can reply.")
    if not target:
        errors.append("Tell us which page or sticker this is about.")
    if len(desc) < 20:
        errors.append("Please describe the problem (at least a sentence).")
    if kind in ("copyright", "trademark") and form.get("good_faith") not in ("on", "1", True):
        errors.append("Please confirm the good-faith statement.")
    if errors:
        raise InputError(" ".join(errors))
    h = ip_hash(ip)
    day_ago = db.iso(db.now() - timedelta(days=1))
    if (
        conn.execute(
            "SELECT COUNT(*) AS n FROM claims WHERE ip_hash = ? AND created_at > ?", (h, day_ago)
        ).fetchone()["n"]
        >= CLAIMS_PER_IP_PER_DAY
    ):
        raise InputError("We've received several claims from you today; please try tomorrow.")
    if (
        conn.execute("SELECT COUNT(*) AS n FROM claims WHERE status = 'open'").fetchone()["n"]
        >= OPEN_CLAIMS_CAP
    ):
        raise InputError("Our claims inbox is full right now; please email us instead.")
    cur = conn.execute(
        """INSERT INTO claims (kind, name, email, organization, target_url, original_url,
                               description, good_faith, user_id, ip_hash, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            kind,
            name,
            email,
            org,
            target,
            original,
            desc,
            int(form.get("good_faith") in ("on", "1", True)),
            user["id"] if user else None,
            h,
            db.iso(db.now()),
        ),
    )
    return conn.execute("SELECT * FROM claims WHERE id = ?", (cur.lastrowid,)).fetchone()


def list_claims(conn: sqlite3.Connection, status: str | None = "open") -> list[dict]:
    if status:
        return conn.execute(
            "SELECT * FROM claims WHERE status = ? ORDER BY id DESC", (status,)
        ).fetchall()
    return conn.execute("SELECT * FROM claims ORDER BY id DESC LIMIT 500").fetchall()


def resolve_claim(conn: sqlite3.Connection, claim_id: int, status: str, note: str = "") -> bool:
    if status not in ("open", "resolved", "dismissed"):
        raise InputError("Bad status.")
    return bool(
        conn.execute(
            "UPDATE claims SET status = ?, admin_note = ?, resolved_at = ? WHERE id = ?",
            (
                status,
                clean_text(note, 1000),
                None if status == "open" else db.iso(db.now()),
                claim_id,
            ),
        ).rowcount
    )


def stats(conn: sqlite3.Connection) -> dict:
    one = lambda sql: conn.execute(sql).fetchone()["n"]  # noqa: E731
    return {
        "users": one("SELECT COUNT(*) AS n FROM users"),
        "events": one("SELECT COUNT(*) AS n FROM events"),
        "public": one("SELECT COUNT(*) AS n FROM events WHERE status = 'public'"),
        "pending": one("SELECT COUNT(*) AS n FROM events WHERE status = 'pending'"),
        "untagged": one("SELECT COUNT(*) AS n FROM events WHERE status = 'public' AND tags = ''"),
        "calendars": one("SELECT COUNT(*) AS n FROM calendars"),
        "public_calendars": one("SELECT COUNT(*) AS n FROM calendars WHERE is_public = 1"),
        "listed_calendars": one(
            "SELECT COUNT(*) AS n FROM calendars WHERE is_public = 1 AND listing = 'listed'"
        ),
        "pending_listings": one(
            "SELECT COUNT(*) AS n FROM calendars WHERE is_public = 1 AND listing = 'pending'"
        ),
        "open_claims": one("SELECT COUNT(*) AS n FROM claims WHERE status = 'open'"),
        "pending_translations": one(
            "SELECT COUNT(*) AS n FROM translations WHERE status = 'proposed'"
        ),
    }


# ------------------------------------------------------------------ front page
# The front page is laid out from named site calendars, each themed into its own section,
# rather than from whatever happens to be popular. A calendar that doesn't exist (yet) leaves
# its section out. Stories come from International Days.
# Two rows of four on a wide screen, four rows of two on a narrow one (`.features-grid`).
FRONT_FEATURES = (
    *("animals", "fruit", "mushrooms", "flowers"),
    *("dishes", "minerals", "emoji", "cities"),
)
FRONT_SKY = "astronomy"
FRONT_FEATURE_MAX = 12  # events per "of the day" card, stepped through with arrows
# Name days: every site calendar whose slug starts with this, one country each, stepped through
# with arrows. The interface language picks the country shown first.
FRONT_NAME_DAYS_PREFIX = "name-days-"
FRONT_NAME_DAYS_BY_LANG = {
    "lt": "LT",
    "lv": "LV",
    "et": "EE",
    "pl": "PL",
    "cs": "CZ",
    "sk": "SK",
    "hu": "HU",
    "hr": "HR",
    "bg": "BG",
    "el": "GR",
}
FRONT_NAME_DAYS_DEFAULT = "LT"
# The three-up row under the fold: one country calendar's events of the day at a time, stepped
# through with arrows like the name days. The interface language's country comes first, then
# the rest by title; calendars with nothing that day are skipped.
FRONT_ROW_BY_LANG = {"en": "US", "lt": "LT", "th": "TH"}
FRONT_ROW_SIZE = 3


def name_days(conn: sqlite3.Connection, month: int, day: int, year: int) -> list[dict]:
    """Each name-day calendar with names on this day: {calendar, country, names}, in
    country-code order."""
    out = []
    for r in conn.execute(
        "SELECT slug FROM calendars WHERE owner_id IS NULL AND slug LIKE ? ORDER BY slug",
        (FRONT_NAME_DAYS_PREFIX + "%",),
    ).fetchall():
        cal, rows = site_calendar_day(conn, r["slug"], month, day, year)
        if cal and rows:
            # The country is the calendar's, not the first name's: a name shared with another
            # country's set (Adomas, Ieva) is one event scoped to whichever set added it first.
            cc = _country_by_slug().get(r["slug"][len(FRONT_NAME_DAYS_PREFIX) :])
            out.append(
                {
                    "calendar": cal,
                    "country": cc or rows[0]["scope"],
                    "names": [e["name"] for e in rows],
                }
            )
    return sorted(out, key=lambda nd: nd["country"])


def site_calendar_day(
    conn: sqlite3.Connection, slug: str, month: int, day: int, year: int
) -> tuple[dict | None, list[dict]]:
    """A site-owned public calendar and its events on one day, most liked first."""
    c = get_calendar_by_path(conn, None, slug)
    if not c or c["hidden"] or not c["is_public"]:
        return None, []
    rows = conn.execute(
        EVENT_SELECT.replace(
            "FROM events e",
            ", ce.emoji AS emoji_override FROM calendar_events ce"
            " JOIN occurrences e ON e.id = ce.event_id",
            1,
        )
        + """ WHERE ce.calendar_id = ? AND e.month = ? AND e.day = ?
              AND (e.year IS NULL OR e.year = ?) AND e.status = 'public' AND e.hidden = 0
              AND COALESCE(u.banned, 0) = 0
            ORDER BY likes DESC, e.popularity DESC, e.name COLLATE NOCASE""",
        (c["id"], month, day, year),
    ).fetchall()
    for r in rows:
        r["shown_emoji"] = r["emoji_override"] or r["emoji"]
    return c, rows


def front_row(conn: sqlite3.Connection, month: int, day: int, year: int, lang: str) -> list[dict]:
    """The country calendars the three-up row steps through, each {calendar, events} with its
    events that day; calendars with nothing on the day are left out."""
    first = FRONT_ROW_BY_LANG.get(lang, "")
    out = []
    for r in conn.execute(
        "SELECT slug FROM calendars WHERE owner_id IS NULL AND country IS NOT NULL"
        " ORDER BY country != ?, title COLLATE NOCASE",
        (first,),
    ).fetchall():
        cal, rows = site_calendar_day(conn, r["slug"], month, day, year)
        if cal and rows:
            out.append({"calendar": cal, "events": rows[:FRONT_ROW_SIZE]})
    return out


def month_emoji(conn: sqlite3.Connection, month: int, year: int) -> dict[int, str]:
    """Day -> the emoji of that day's most liked International Days event, for the month grid."""
    c = get_calendar_by_path(conn, None, INTERNATIONAL_SLUG)
    if not c:
        return {}
    out: dict[int, str] = {}
    for r in conn.execute(
        """SELECT e.day, COALESCE(NULLIF(ce.emoji, ''), e.emoji) AS emoji
           FROM calendar_events ce JOIN occurrences e ON e.id = ce.event_id
           WHERE ce.calendar_id = ? AND e.month = ? AND (e.year IS NULL OR e.year = ?)
             AND e.status = 'public' AND e.hidden = 0
           ORDER BY e.day, (SELECT COUNT(*) FROM event_likes l WHERE l.event_id = e.id) DESC,
                    e.popularity DESC, e.id""",
        (c["id"], month, year),
    ):
        if r["emoji"] and r["day"] not in out:
            out[r["day"]] = r["emoji"]
    return out


def _front_stories(
    conn: sqlite3.Connection, month: int, day: int, year: int, lang: str, row: list[dict]
) -> tuple[dict | None, list[dict], dict | None]:
    """(International Days, the day's stories, the country calendar they came from if not
    International). On a day International Days has nothing, the stories come from the
    visitor's country calendar (by interface language), else the first country in the row;
    on a fresh site without International Days, from the whole library."""
    intl, stories = site_calendar_day(conn, INTERNATIONAL_SLUG, month, day, year)
    if intl is None:
        stories = day_events(conn, None, month, day, year)
        for e in stories:
            e["shown_emoji"] = e["emoji"]
        return None, stories, None
    if stories:
        return intl, stories, None
    home = country_calendar(conn, FRONT_ROW_BY_LANG.get(lang, ""))
    if home:
        cal, rows = site_calendar_day(conn, home["slug"], month, day, year)
        if cal and rows:
            return intl, rows, cal
    if row:  # the row holds three; the lead and "Also today" want the whole day
        cal, rows = site_calendar_day(conn, row[0]["calendar"]["slug"], month, day, year)
        return intl, rows, cal
    return intl, [], None


def front_page(
    conn: sqlite3.Connection, user: dict | None, month: int, day: int, year: int, lang: str
) -> dict:
    """Everything the front page shows for one day, translated into `lang`."""
    row = front_row(conn, month, day, year, lang)
    intl, stories, source = _front_stories(conn, month, day, year, lang, row)
    if source is not None:  # the lead comes from a country calendar: not in the row twice
        row = [r for r in row if r["calendar"]["id"] != source["id"]]
    if user:  # the viewer's own events that day, after the paper's
        seen = {e["id"] for e in stories}
        stories += [
            e
            for e in day_events(conn, user, month, day, year)
            if e["owner_id"] == user["id"] and e["id"] not in seen
        ]
    # The lead is the first story with a write-up; a bare name makes a poor headline.
    lead_at = next((i for i, e in enumerate(stories) if e.get("description")), 0)
    lead = stories.pop(lead_at) if stories else None

    features = []
    for slug in FRONT_FEATURES:
        cal, rows = site_calendar_day(conn, slug, month, day, year)
        if cal and rows:  # stepped through with arrows on the page
            features.append({"calendar": cal, "events": rows[:FRONT_FEATURE_MAX]})

    sky_cal, sky = site_calendar_day(conn, FRONT_SKY, month, day, year)
    names = name_days(conn, month, day, year)
    from . import dates as _dates

    (tm, td) = _dates.prev_next(month, day)[1]
    ty = year + (tm < month)
    _, tomorrow, _ = _front_stories(conn, tm, td, ty, lang, front_row(conn, tm, td, ty, lang))

    translate_events(
        conn,
        [
            *([lead] if lead else []),
            *stories,
            *(e for f in features for e in f["events"]),
            *sky,
            *tomorrow,
            *(e for r in row for e in r["events"]),
        ],
        lang,
    )
    translate_calendars(
        conn,
        [f["calendar"] for f in features]
        + [nd["calendar"] for nd in names]
        + [r["calendar"] for r in row]
        + ([sky_cal] if sky_cal else [])
        + ([source] if source else []),
        lang,
    )
    return {
        "stories_calendar": source,
        "lead": lead,
        "stories": stories,
        "features": features,
        "sky_calendar": sky_cal,
        "sky": sky,
        "name_days": names,
        "name_days_first": FRONT_NAME_DAYS_BY_LANG.get(lang, FRONT_NAME_DAYS_DEFAULT),
        "row": row,
        "tomorrow": tomorrow[:3],
        "tomorrow_key": _dates.key(tm, td),
    }


def group_day(events: list[dict], event_cal: dict[int, dict]) -> dict:
    """A day page laid out like the front page: the stories (International Days' events,
    the viewer's own, anything without a listed calendar), then one section per other site or
    listed calendar, and the name-day calendars as name lists. `event_cal` is
    `event_calendars`' pick of one calendar per event."""
    stories: list[dict] = []
    sections: dict[int, dict] = {}
    names: dict[int, dict] = {}
    for e in events:
        c = event_cal.get(e["id"])
        if c is None or (c["owner_id"] is None and c["slug"] == INTERNATIONAL_SLUG):
            stories.append(e)
        elif c["owner_id"] is None and c["slug"].startswith(FRONT_NAME_DAYS_PREFIX):
            cc = _country_by_slug().get(c["slug"][len(FRONT_NAME_DAYS_PREFIX) :], e["scope"])
            names.setdefault(c["id"], {"calendar": c, "country": cc, "names": []})
            names[c["id"]]["names"].append(e["name"])
        else:
            sections.setdefault(c["id"], {"calendar": c, "events": []})["events"].append(e)
    return {
        "stories": stories,
        "sections": sorted(sections.values(), key=lambda s: s["calendar"]["title"].lower()),
        "name_days": sorted(names.values(), key=lambda n: n["country"]),
    }


def event_home_calendars(conn: sqlite3.Connection, event_id: int, limit: int = 8) -> list[dict]:
    """The public calendars an event is in that anyone may browse: site calendars and listed
    ones, International Days first."""
    return conn.execute(
        CALENDAR_SELECT
        + " JOIN calendar_events ce ON ce.calendar_id = c.id WHERE ce.event_id = ?"
        + f" AND (({LISTED_SQL}) OR (c.owner_id IS NULL AND c.is_public = 1 AND c.hidden = 0))"
        + f" ORDER BY (c.owner_id IS NULL AND c.slug = '{INTERNATIONAL_SLUG}') DESC,"
        + " likes DESC, c.title"
        + " LIMIT ?",
        (event_id, limit),
    ).fetchall()


def month_stories(conn: sqlite3.Connection, month: int, year: int) -> dict[int, list[dict]]:
    """Day -> International Days' events that day, most liked first; {} without it."""
    c = get_calendar_by_path(conn, None, INTERNATIONAL_SLUG)
    if not c:
        return {}
    out: dict[int, list[dict]] = {}
    for r in conn.execute(
        EVENT_SELECT.replace(
            "FROM events e",
            ", ce.emoji AS emoji_override FROM calendar_events ce"
            " JOIN occurrences e ON e.id = ce.event_id",
            1,
        )
        + """ WHERE ce.calendar_id = ? AND e.month = ? AND (e.year IS NULL OR e.year = ?)
              AND e.status = 'public' AND e.hidden = 0 AND COALESCE(u.banned, 0) = 0
            ORDER BY e.day, likes DESC, e.popularity DESC, e.name COLLATE NOCASE""",
        (c["id"], month, year),
    ):
        r["shown_emoji"] = r["emoji_override"] or r["emoji"]
        out.setdefault(r["day"], []).append(r)
    return out


def site_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """The library's size for the masthead: public events, tags in use, browsable calendars."""
    events = conn.execute(
        "SELECT COUNT(*) AS n FROM events e LEFT JOIN users u ON u.id = e.owner_id"
        " WHERE e.status = 'public' AND e.hidden = 0 AND COALESCE(u.banned, 0) = 0"
    ).fetchone()["n"]
    calendars = conn.execute(
        "SELECT COUNT(*) AS n FROM calendars c LEFT JOIN users u ON u.id = c.owner_id"
        f" WHERE ({LISTED_SQL}) OR (c.owner_id IS NULL AND c.slug = '{INTERNATIONAL_SLUG}')"
    ).fetchone()["n"]
    tags = sum(1 for n in tag_counts(conn).values() if n)
    return {"events": events, "calendars": calendars, "tags": tags}


# Order of a person's own events on /my/calendars: what needs their attention first.
SUBMISSION_ORDER = {"rejected": 0, "pending": 1, "private": 2, "public": 3}


def user_events(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """Everything a person added, with its review state: declined first (it says why), then in
    review, private, public; taken-down ones last."""
    rows = conn.execute(
        EVENT_SELECT + " WHERE e.owner_id = ? ORDER BY e.month, e.day, e.name COLLATE NOCASE",
        (user_id,),
    ).fetchall()
    rows = [next_date(conn, e) for e in rows]
    return sorted(rows, key=lambda e: (bool(e["hidden"]), SUBMISSION_ORDER.get(e["status"], 9)))
