"""Thin sqlite layer: one connection per unit of work, plain SQL, rows as dicts.

Same shape as sticker.homes': WAL, explicit BEGIN/COMMIT, `PRAGMA user_version`
migrations appended to `_migrate`.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS mastodon_apps (
    instance      TEXT PRIMARY KEY,
    client_id     TEXT NOT NULL,
    client_secret TEXT NOT NULL,
    redirect_uri  TEXT NOT NULL,
    scopes        TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id                 INTEGER PRIMARY KEY,
    instance           TEXT NOT NULL,   -- a Mastodon server, or 'atproto' for Bluesky
    remote_id          TEXT NOT NULL,
    acct               TEXT NOT NULL,   -- username@instance (Bluesky: the handle), lower-cased
    username           TEXT NOT NULL,
    display_name       TEXT NOT NULL DEFAULT '',
    avatar_url         TEXT NOT NULL DEFAULT '',
    profile_url        TEXT NOT NULL DEFAULT '',
    account_created_at TEXT,
    is_admin           INTEGER NOT NULL DEFAULT 0,  -- set with `ct admin grant`
    banned             INTEGER NOT NULL DEFAULT 0,
    lang               TEXT,            -- content language picked in the footer; NULL: automatic
    created_at         TEXT NOT NULL,
    last_login_at      TEXT NOT NULL,
    UNIQUE (instance, remote_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS users_acct ON users (acct);

-- An event is one named observance on a day of the year ("International Chess Day")
-- with its key emoji. status:
--   private   only the owner (and admins) can see or use it
--   pending   submitted to the public library, waiting for an admin
--   public    approved: in the public library, anyone can use it
--   rejected  the admin said no (review_note says why); still private
-- `hidden` is an admin takedown: unusable and unserved for everyone but the owner and
-- admins. `year` is NULL for "every year", or the one year an event is for (an eclipse).
-- `moves` marks a day on another date each year (Labor Day, Easter): its dates are in
-- `event_dates`, and month/day here are only the date it was imported under, its key. Read
-- the `occurrences` view for anything about dates. `owner_id` is NULL for the curated seed
-- library.
CREATE TABLE IF NOT EXISTS events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    slug         TEXT NOT NULL UNIQUE,
    name         TEXT NOT NULL,
    emoji        TEXT NOT NULL DEFAULT '',    -- one base codepoint as the character; '' = needs one
    month        INTEGER NOT NULL,
    day          INTEGER NOT NULL,
    year         INTEGER,
    moves        INTEGER NOT NULL DEFAULT 0,    -- 1: dated per year in event_dates
    scope        TEXT NOT NULL DEFAULT 'WW',  -- 'WW' or ISO 3166-1 alpha-2: the (first) country
    also_in      TEXT NOT NULL DEFAULT '',    -- further countries, space separated
    tags         TEXT NOT NULL DEFAULT '',    -- space separated, from services.TAGS
    description  TEXT NOT NULL DEFAULT '',
    url          TEXT NOT NULL DEFAULT '',    -- https:// source / official page
    links        TEXT NOT NULL DEFAULT '',    -- further ones, one per line
    source       TEXT NOT NULL DEFAULT 'user',  -- which import it came from; never shown
    source_lang  TEXT NOT NULL DEFAULT 'en',    -- language name/description are written in
    popularity   INTEGER NOT NULL DEFAULT 0,    -- Wikipedias covering it; ranks after likes
    wikidata     TEXT,                          -- Wikidata item (Q...) it was imported from
    status       TEXT NOT NULL DEFAULT 'private',
    review_note  TEXT NOT NULL DEFAULT '',
    reviewed_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at  TEXT,
    submitted_at TEXT,
    hidden       INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_date ON events (month, day);
CREATE INDEX IF NOT EXISTS events_owner ON events (owner_id);
CREATE INDEX IF NOT EXISTS events_status ON events (status);

-- When a moving event (events.moves) falls: usually a date per year, but a person's event may
-- have several in one. A year without a row is one it isn't shown in. Written by the event form,
-- `ct moving import` and `ct calendar import` (see moving.py).
CREATE TABLE IF NOT EXISTS event_dates (
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    year     INTEGER NOT NULL,
    month    INTEGER NOT NULL,
    day      INTEGER NOT NULL,
    PRIMARY KEY (event_id, year, month, day)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS event_dates_date ON event_dates (month, day, year);

-- Where to read more about an event: its Wikipedia article, the day's own website. Shown in
-- this order under "Sources" on its page, after which comes `events.url`. Curated: written only
-- by `ct sources import` from seed/sources.json.
CREATE TABLE IF NOT EXISTS event_sources (
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    title    TEXT NOT NULL,
    url      TEXT NOT NULL,
    PRIMARY KEY (event_id, position)
) WITHOUT ROWID;

-- Full-text index over name/tags/description (trigram: matches inside words).
CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(
    name, tags, description, content='events', content_rowid='id', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS events_fts_ai AFTER INSERT ON events BEGIN
    INSERT INTO events_fts (rowid, name, tags, description)
    VALUES (new.id, new.name, new.tags, new.description);
END;
CREATE TRIGGER IF NOT EXISTS events_fts_ad AFTER DELETE ON events BEGIN
    INSERT INTO events_fts (events_fts, rowid, name, tags, description)
    VALUES ('delete', old.id, old.name, old.tags, old.description);
END;
CREATE TRIGGER IF NOT EXISTS events_fts_au AFTER UPDATE OF name, tags, description ON events BEGIN
    INSERT INTO events_fts (events_fts, rowid, name, tags, description)
    VALUES ('delete', old.id, old.name, old.tags, old.description);
    INSERT INTO events_fts (rowid, name, tags, description)
    VALUES (new.id, new.name, new.tags, new.description);
END;

-- Likes on events (the ranking on day pages).
CREATE TABLE IF NOT EXISTS event_likes (
    event_id   INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (event_id, user_id)
);
CREATE INDEX IF NOT EXISTS event_likes_user ON event_likes (user_id);

-- A calendar collects events (an event can be in many calendars). It is the dataset a
-- Pebble watch (or anything else) loads as JSON. `is_public` is "anyone with the link";
-- `listing` is the directory part:
--   unlisted  only reachable by its link (the default)
--   pending   the owner asked to be listed; waiting for an admin
--   listed    an admin approved it
--   rejected  the admin said no (listing_note says why); still unlisted
CREATE TABLE IF NOT EXISTS calendars (
    id          INTEGER PRIMARY KEY,
    owner_id    INTEGER REFERENCES users(id) ON DELETE CASCADE,  -- NULL = the official one
    slug        TEXT NOT NULL,
    title       TEXT NOT NULL,
    blurb       TEXT NOT NULL DEFAULT '',
    emoji       TEXT NOT NULL DEFAULT '',
    source_lang TEXT NOT NULL DEFAULT 'en',      -- language title/blurb are written in
    country     TEXT,                            -- site calendar of one country (ISO code)
    tag         TEXT NOT NULL DEFAULT '',        -- its spec's; read shown_tag instead (services)
    clippings   INTEGER NOT NULL DEFAULT 0,      -- 1: its owner's default, where Clip puts events
    clipped_at  TEXT,                            -- last clip into it: the next one follows
    is_public   INTEGER NOT NULL DEFAULT 0,
    hidden      INTEGER NOT NULL DEFAULT 0,      -- admin takedown
    listing              TEXT NOT NULL DEFAULT 'unlisted',
    listing_note         TEXT NOT NULL DEFAULT '',
    listing_requested_at TEXT,
    listing_reviewed_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    listing_reviewed_at  TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS calendars_path ON calendars (COALESCE(owner_id, 0), slug);
CREATE INDEX IF NOT EXISTS calendars_listing ON calendars (listing);

-- Former addresses of site calendars that were renamed or merged into another ("Astronomy
-- 2027" into Astronomy), so old links, and watches holding the old id, still work.
CREATE TABLE IF NOT EXISTS calendar_aliases (
    slug        TEXT PRIMARY KEY,
    old_id      INTEGER NOT NULL,
    calendar_id INTEGER NOT NULL REFERENCES calendars(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS calendar_likes (
    calendar_id INTEGER NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (calendar_id, user_id)
);
CREATE INDEX IF NOT EXISTS calendar_likes_user ON calendar_likes (user_id);

-- Which events a calendar holds. `emoji` overrides the event's key emoji in this
-- calendar only ('' = use the event's).
CREATE TABLE IF NOT EXISTS calendar_events (
    calendar_id INTEGER NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
    event_id    INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    emoji       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    PRIMARY KEY (calendar_id, event_id)
);
CREATE INDEX IF NOT EXISTS calendar_events_event ON calendar_events (event_id);

-- Copyright / trademark / abuse claims from the public form. Nothing acts on
-- these automatically: an admin reads them (`ct claims`, /admin) and hides the
-- event or calendar by hand. `ip_hash` is a keyed hash, only for rate limits.
CREATE TABLE IF NOT EXISTS claims (
    id           INTEGER PRIMARY KEY,
    kind         TEXT NOT NULL,          -- copyright | trademark | abuse | other
    name         TEXT NOT NULL,
    email        TEXT NOT NULL,
    organization TEXT NOT NULL DEFAULT '',
    target_url   TEXT NOT NULL,          -- the celebratetoday.app page in question
    original_url TEXT NOT NULL DEFAULT '',
    description  TEXT NOT NULL,
    good_faith   INTEGER NOT NULL DEFAULT 0,
    user_id      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    ip_hash      TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'open',  -- open | resolved | dismissed
    admin_note   TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    resolved_at  TEXT
);
CREATE INDEX IF NOT EXISTS claims_status ON claims (status);
CREATE INDEX IF NOT EXISTS claims_ip ON claims (ip_hash, created_at);

-- A Pebble watch linked to an account, so its phone can read the owner's private calendars.
-- The settings page asks for a link (code + secret token), opens /pebble/link?code=... in a
-- real browser where the owner logs in and confirms. Until then user_id is NULL and the token
-- opens nothing. Only a hash of the token is stored. Revoking deletes the row.
CREATE TABLE IF NOT EXISTS watch_links (
    id           INTEGER PRIMARY KEY,
    code         TEXT NOT NULL UNIQUE,
    token_hash   TEXT NOT NULL UNIQUE,
    user_id      INTEGER REFERENCES users(id) ON DELETE CASCADE,
    created_at   TEXT NOT NULL,
    linked_at    TEXT,
    last_used_at TEXT,
    device       TEXT NOT NULL DEFAULT 'watch'
);
CREATE INDEX IF NOT EXISTS watch_links_user ON watch_links (user_id);

-- Calendars a user subscribed to, shown on /mytoday and /mytoday.json: their own or public ones.
CREATE TABLE IF NOT EXISTS calendar_subscriptions (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    calendar_id INTEGER NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (user_id, calendar_id)
);
CREATE INDEX IF NOT EXISTS calendar_subscriptions_calendar ON calendar_subscriptions (calendar_id);

-- Translated text of one field of an event or a calendar, in one language. The source text
-- stays on the event/calendar row (in its source_lang); readers fall back from approved to
-- machine to that source text. Exactly one of event_id / calendar_id is set.
--   field   event: name | description; calendar: title | blurb (services.TRANSLATABLE)
--   lang    a code from config.LANGUAGES (e.g. 'lt', 'zh-Hans'), never the row's source_lang
--   status  machine   filled by a script (Wikidata, python-holidays, a model): shown when
--                     nothing is approved
--           proposed  suggested by a person or a token; shown to nobody until reviewed
--           approved  checked by the owner or an admin, or imported from a trusted source;
--                     shown first
--           rejected  a proposal the reviewer turned down (kept so it isn't re-proposed)
--   origin  who/what wrote it: 'web', 'wikidata', 'python-holidays', 'machine:<model>', ...
--   author_id / token_id  the user, and the personal access token if one was used (the
--           token table comes later, so token_id has no foreign key yet)
--   source_hash  services.source_hash() of the source text when this was written, so
--           later code can spot translations of text that has since changed
-- At most one machine and one approved row per (target, lang, field); proposals may pile up.
CREATE TABLE IF NOT EXISTS translations (
    id          INTEGER PRIMARY KEY,
    event_id    INTEGER REFERENCES events(id) ON DELETE CASCADE,
    calendar_id INTEGER REFERENCES calendars(id) ON DELETE CASCADE,
    field       TEXT NOT NULL,
    lang        TEXT NOT NULL,
    text        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'proposed',
    origin      TEXT NOT NULL DEFAULT '',
    author_id   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    token_id    INTEGER,
    source_hash TEXT NOT NULL DEFAULT '',
    reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    CHECK ((event_id IS NULL) != (calendar_id IS NULL))
);
-- The read path: one lookup per page by (target, lang) over the rows that can be shown.
CREATE UNIQUE INDEX IF NOT EXISTS translations_event_shown
    ON translations (event_id, lang, field, status)
    WHERE event_id IS NOT NULL AND status IN ('approved', 'machine');
CREATE UNIQUE INDEX IF NOT EXISTS translations_calendar_shown
    ON translations (calendar_id, lang, field, status)
    WHERE calendar_id IS NOT NULL AND status IN ('approved', 'machine');
-- The review queues (oldest proposals first, per language) and the per-author daily limit.
CREATE INDEX IF NOT EXISTS translations_queue ON translations (status, lang, created_at);
CREATE INDEX IF NOT EXISTS translations_author ON translations (author_id, created_at);

-- Personal access tokens for scripts and AI agents: the /api/v1 routes and the MCP endpoint
-- at /mcp. Only a hash of the token is stored; `prefix` is its start, shown so the owner can
-- tell tokens apart. trust:
--   standard  what the token proposes waits for review (the default)
--   trusted   only an admin's own token: its proposals can be approved on the spot
-- `rate_limit` is requests per minute. Revoking deletes the row.
CREATE TABLE IF NOT EXISTS access_tokens (
    id           INTEGER PRIMARY KEY,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    prefix       TEXT NOT NULL,
    token_hash   TEXT NOT NULL UNIQUE,
    trust        TEXT NOT NULL DEFAULT 'standard',
    rate_limit   INTEGER NOT NULL DEFAULT 60,
    created_at   TEXT NOT NULL,
    last_used_at TEXT
);
CREATE INDEX IF NOT EXISTS access_tokens_user ON access_tokens (user_id);
"""

SCHEMA_VERSION = 15


def _migrate(conn: sqlite3.Connection, version: int) -> None:
    """Bring an existing database from `version` up to SCHEMA_VERSION, one step at a time."""
    if version < 1:
        pass  # v1: initial schema, created by SCHEMA above
    if version < 2:
        pass  # v2: watch_links, created by SCHEMA above (CREATE TABLE IF NOT EXISTS)
    if version < 3:
        pass  # v3: calendar_subscriptions, created by SCHEMA above
    if version < 4:
        # v4: which kind of device a link is for (watch, android). Fresh databases already
        # have the column from SCHEMA above.
        cols = {r[1] for r in conn.execute("PRAGMA table_info(watch_links)")}
        if "device" not in cols:
            conn.execute("ALTER TABLE watch_links ADD COLUMN device TEXT NOT NULL DEFAULT 'watch'")
    if version < 5:
        # v5: content translations. The table comes from SCHEMA above; existing events and
        # calendars were all written in English.
        for table in ("events", "calendars"):
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            if "source_lang" not in cols:
                conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN source_lang TEXT NOT NULL DEFAULT 'en'"
                )
    if version < 6:
        # v6: the content language a person picked (NULL: worked out per request).
        cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        if "lang" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN lang TEXT")
    if version < 7:
        # v7: country calendars (`ct curate` fills them and renames the old site calendars).
        cols = {r[1] for r in conn.execute("PRAGMA table_info(calendars)")}
        if "country" not in cols:
            conn.execute("ALTER TABLE calendars ADD COLUMN country TEXT")
    if version < 8:
        # v8: a starting popularity (Wikipedia sitelinks) and the Wikidata item an event
        # came from (`ct wikidata import`).
        cols = {r[1] for r in conn.execute("PRAGMA table_info(events)")}
        if "popularity" not in cols:
            conn.execute("ALTER TABLE events ADD COLUMN popularity INTEGER NOT NULL DEFAULT 0")
        if "wikidata" not in cols:
            conn.execute("ALTER TABLE events ADD COLUMN wikidata TEXT")
    if version < 9:
        # v9: days that move (`ct moving import` fills event_dates).
        cols = {r[1] for r in conn.execute("PRAGMA table_info(events)")}
        if "moves" not in cols:
            conn.execute("ALTER TABLE events ADD COLUMN moves INTEGER NOT NULL DEFAULT 0")
    if version < 10:
        # v10: each person's Clippings, made on their first clip.
        cols = {r[1] for r in conn.execute("PRAGMA table_info(calendars)")}
        if "clippings" not in cols:
            conn.execute("ALTER TABLE calendars ADD COLUMN clippings INTEGER NOT NULL DEFAULT 0")
    if version < 11:
        # v11: the calendar last clipped into.
        cols = {r[1] for r in conn.execute("PRAGMA table_info(calendars)")}
        if "clipped_at" not in cols:
            conn.execute("ALTER TABLE calendars ADD COLUMN clipped_at TEXT")
    if version < 12:
        pass  # v12: event_sources, created by SCHEMA above
    if version < 13:
        # v13: more countries and links per event, and more than one date in a year.
        cols = {r[1] for r in conn.execute("PRAGMA table_info(events)")}
        for col in ("also_in", "links"):
            if col not in cols:
                conn.execute(f"ALTER TABLE events ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
        _widen_event_dates(conn)
    if version < 14:
        # v14: what kind of site calendar it is ("tag" in its spec, filled by `ct load-seeds`).
        cols = {r[1] for r in conn.execute("PRAGMA table_info(calendars)")}
        if "tag" not in cols:
            conn.execute("ALTER TABLE calendars ADD COLUMN tag TEXT NOT NULL DEFAULT ''")
    if version < 15:
        pass  # v15: access_tokens, created by SCHEMA above
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS calendars_clippings ON calendars (owner_id)"
        " WHERE clippings = 1"
    )
    _create_occurrences(conn)
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS events_wikidata ON events (wikidata)"
        " WHERE wikidata IS NOT NULL"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS calendars_country ON calendars (country)"
        " WHERE owner_id IS NULL AND country IS NOT NULL"
    )


def _widen_event_dates(conn: sqlite3.Connection) -> None:
    """Rebuild `event_dates` with the whole date in its key (it was one date per year)."""
    keys = [r[1] for r in conn.execute("PRAGMA table_info(event_dates)") if r[5]]
    if "month" in keys:
        return
    conn.execute("DROP VIEW IF EXISTS occurrences")  # it reads the table; made again after this
    conn.execute(
        """CREATE TABLE event_dates_new (
               event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
               year     INTEGER NOT NULL,
               month    INTEGER NOT NULL,
               day      INTEGER NOT NULL,
               PRIMARY KEY (event_id, year, month, day)
           ) WITHOUT ROWID"""
    )
    conn.execute(
        "INSERT INTO event_dates_new (event_id, year, month, day)"
        " SELECT event_id, year, month, day FROM event_dates"
    )
    conn.execute("DROP TABLE event_dates")
    conn.execute("ALTER TABLE event_dates_new RENAME TO event_dates")
    conn.execute("CREATE INDEX event_dates_date ON event_dates (month, day, year)")


def _create_occurrences(conn: sqlite3.Connection) -> None:
    """`occurrences`: events with the date each falls on. One row per event, except a moving
    one has a row per date with that date's month, day and year. Its columns are the events
    table's, so it is made again whenever that changes."""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(events)")]
    plain = ", ".join(f"e.{c}" for c in cols)
    dated = ", ".join(f"d.{c}" if c in ("month", "day", "year") else f"e.{c}" for c in cols)
    conn.execute("DROP VIEW IF EXISTS occurrences")
    conn.execute(
        f"CREATE VIEW occurrences AS SELECT {plain} FROM events e WHERE e.moves = 0"
        f" UNION ALL SELECT {dated} FROM event_dates d JOIN events e ON e.id = d.event_id"
        " WHERE e.moves = 1"
    )


def now() -> datetime:
    return datetime.now(UTC)


def iso(dt: datetime) -> str:
    """Stable, sortable UTC timestamp format used everywhere in the database."""
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _dict_factory(cursor: sqlite3.Cursor, row: tuple) -> dict:
    return {col[0]: row[i] for i, col in enumerate(cursor.description)}


def init_db(path: Path | None = None) -> None:
    path = path or settings.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version < SCHEMA_VERSION:
            _migrate(conn, version)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


_writes = 0
_writes_lock = threading.Lock()


def writes() -> int:
    """How many times this process has written to the database, for `memo.Memo`."""
    return _writes


def _count_write() -> None:
    global _writes
    with _writes_lock:
        _writes += 1


@contextmanager
def _transaction(path: Path | None, begin: str, read_only: bool) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(path or settings.db_path, timeout=10, isolation_level=None)
    conn.row_factory = _dict_factory
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        if read_only:
            conn.execute("PRAGMA query_only=ON")
        conn.execute(begin)
        yield conn
        conn.execute("COMMIT")
        if not read_only:
            _count_write()
    except BaseException:
        if conn.in_transaction:  # BEGIN itself may be what failed
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def connect(path: Path | None = None):
    """One unit of work that may write. Commits on success, rolls back on error.

    Holds the database's only write lock throughout, so never do network
    requests, image work or anything else slow inside it. Use `read` when
    nothing is written.
    """
    # Take the write lock up front: no busy upgrade, no check-then-write races.
    return _transaction(path, "BEGIN IMMEDIATE", read_only=False)


def read(path: Path | None = None):
    """A read-only unit of work: a consistent snapshot that blocks nobody (WAL)."""
    return _transaction(path, "BEGIN", read_only=True)


def backup(dest_dir: Path | None = None, keep: int = 48) -> Path:
    """Consistent online backup of the database via sqlite's backup API."""
    dest_dir = dest_dir or settings.backup_dir
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = now().strftime("%Y%m%dT%H%M%SZ")
    dest = dest_dir / f"ct-{stamp}.sqlite3"
    src = sqlite3.connect(settings.db_path)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    backups = sorted(dest_dir.glob("ct-*.sqlite3"))
    for old in backups[:-keep] if keep > 0 else []:
        old.unlink()
    return dest
