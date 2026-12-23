"""Days that move: rules, one event with a date per year, calendars by year, merged sets."""

import json
from datetime import date
from pathlib import Path

import pytest
from conftest import login_as, make_user

from celebratetoday import art, dates, db, moving, services

SEED = Path(__file__).parent.parent / "seed"


@pytest.fixture
def on(monkeypatch):
    def set_today(day: date):
        monkeypatch.setattr(dates, "today", lambda: day)

    return set_today


def add(conn, name, month, day, **kw):
    row = {"name": name, "emoji": "🎆", "month": month, "day": day, "scope": "WW", **kw}
    return services.create_event(conn, None, row, source="seed", status="public")


def blue_monday(conn):
    e = add(conn, "Blue Monday", 1, 19)
    services.import_moving(
        conn, [{"name": "Blue Monday", "month": 1, "day": 19, "rule": "3 mon jan"}]
    )
    return e


@pytest.mark.parametrize(
    ("rule", "year", "want"),
    [
        ("3 mon jan", 2027, "2027-01-18"),
        ("last fri apr", 2027, "2027-04-30"),
        ("4 thu nov +1", 2027, "2027-11-26"),
        ("easter", 2027, "2027-03-28"),
        ("easter -47", 2028, "2028-02-29"),
        ("pascha", 2027, "2027-05-02"),
        ("sun>=11-27", 2027, "2027-11-28"),
        ("sun>=01-19", 2027, "2027-01-24"),
        ("day 256", 2028, "2028-09-12"),
        ("end feb", 2028, "2028-02-29"),
        ("friday13", 2027, "2027-08-13"),
    ],
)
def test_rules(rule, year, want):
    assert moving.resolve(rule, year).isoformat() == want


@pytest.mark.parametrize("rule", ["", "6 mon jan", "3 xyz jan", "last mon", "sometimes"])
def test_bad_rules(rule):
    with pytest.raises(ValueError):
        moving.resolve(rule, 2027)


def test_seed_matches_the_library():
    """Every row names a library event, and a weekday or Easter rule gives the very date the
    library has it on (2026): a wrong rule fails here."""
    library = {
        (e["name"], e["month"], e["day"]) for e in json.loads((SEED / "events.json").read_text())
    }
    rows = json.loads((SEED / "moving.json").read_text())
    assert len({(r["name"].lower(), r["month"], r["day"]) for r in rows}) == len(rows) > 350
    for r in rows:
        assert (r["name"], r["month"], r["day"]) in library
        assert moving.dates_for(r)
        if "rule" in r:
            assert moving.resolve(r["rule"], 2026) == date(2026, r["month"], r["day"]), r


def test_moves_on_day_pages_and_exports(client, on):
    on(date(2027, 1, 1))
    with db.connect() as conn:
        blue_monday(conn)
        services.fill_site_calendars(conn)
        intl = services.international_calendar(conn)
    assert "Blue Monday" in client.get("/01-18").text
    assert "Blue Monday" not in client.get("/01-19").text
    assert "Blue Monday" in client.get("/01-17?y=2028").text
    days = client.get(f"/api/calendars/{intl['id']}/export.json").json()["days"]
    assert days["01-18"][0]["y"] == 2027 and days["01-17"][0]["y"] == 2028
    assert "01-19" not in days
    today = client.get("/today.json?date=2027-01-18").json()
    assert [e["name"] for e in today["events"]] == ["Blue Monday"]
    assert client.get("/events").text.count('id="event-') == 1  # once, not once per year


def test_event_page_shows_the_next_date(client, on):
    on(date(2027, 1, 18))
    with db.connect() as conn:
        e = blue_monday(conn)
    page = client.get(f"/e/{e['slug']}").text
    assert "January 18" in page and "on another date each year" in page
    on(date(2027, 1, 19))
    assert "January 17" in client.get(f"/e/{e['slug']}").text  # 2028's
    on(date(2050, 1, 1))
    assert client.get(f"/e/{e['slug']}").status_code == 200  # past the dates we have


def test_import_is_idempotent_and_reports_missing(client):
    with db.connect() as conn:
        blue_monday(conn)
        rows = [
            {"name": "Blue Monday", "month": 1, "day": 19, "rule": "3 mon jan"},
            {"name": "Nope", "month": 1, "day": 1, "rule": "easter"},
        ]
        changed, missing = services.import_moving(conn, rows)
        assert changed == 0 and [r["name"] for r in missing] == ["Nope"]
        # the seed library is loaded by the date in it: still the same event
        with pytest.raises(services.InputError):
            add(conn, "Blue Monday", 1, 19)


def test_clips_follow_the_event_and_edits_keep_its_dates(client, on):
    on(date(2026, 12, 23))
    admin = make_user(admin=True)
    with db.connect() as conn:
        e = blue_monday(conn)
        c = services.create_calendar(conn, admin, "Mine", visibility="unlisted")
        services.add_calendar_events(conn, admin, c["id"], [e["id"]])
        services.update_event(conn, admin, e["id"], {"name": "Blue Mon", "month": 5, "day": 5})
        got = {
            y: [(x["month"], x["day"]) for x in services.calendar_events(conn, c["id"], (y,))]
            for y in (2026, 2027, 2028)
        }
        assert got == {2026: [(1, 19)], 2027: [(1, 18)], 2028: [(1, 17)]}
        assert len(services.calendar_events(conn, c["id"])) == 1
        assert services.get_event(conn, e["id"])["day"] == 19
    login_as(client, admin)
    assert client.get(f"/user/{admin['acct']}/calendar/mine/edit").text.count("Blue Mon") >= 1


def test_calendar_page_by_year(client, on):
    on(date(2026, 12, 23))
    with db.connect() as conn:
        services.import_calendar_spec(
            conn,
            {
                "title": "Sky",
                "emoji": "🔭",
                "events": [
                    {"name": "Galileo", "emoji": "🔭", "month": 2, "day": 15},
                    {"name": "Eclipse", "emoji": "🌑", "month": 8, "day": 2, "year": 2027},
                    {
                        "name": "Perihelion",
                        "emoji": "🌎",
                        "month": 1,
                        "day": 3,
                        "dates": {"2026": "01-03", "2028": "01-05"},
                    },
                ],
            },
        )
        services.import_calendar_spec(
            conn, {"title": "Plain", "events": [{"name": "X", "month": 1, "day": 2}]}
        )
    page = client.get("/calendar/sky").text
    assert "Eclipse" not in page and "Perihelion" in page and 'href="?y=2027"' in page
    page = client.get("/calendar/sky?y=2027").text
    assert "Eclipse" in page and "Galileo" in page and "Perihelion" not in page
    assert 'href="?y=2026"' in page and 'href="?y=2028"' in page and "noindex" in page
    assert "?y=2027&amp;story=" in page
    assert 'href="?y=2029"' not in client.get("/calendar/sky?y=2028").text
    assert "cal-year" not in client.get("/calendar/plain").text


def test_country_holidays_use_the_moving_event(client):
    """A country's "Easter 2027" is the library's Easter, also on a database that had both."""
    spec = {
        "title": "Lithuania",
        "country": "LT",
        "events": [
            {
                "name": "Easter",
                "emoji": "🎆",
                "month": 3,
                "day": 28,
                "year": 2027,
                "tags": "holiday",
            }
        ],
    }
    with db.connect() as conn:
        easter = add(conn, "Easter", 4, 5)
        c, *_ = services.import_calendar_spec(conn, spec)  # before the library knew it moves
        assert [e["id"] for e in services.calendar_events(conn, c["id"])] != [easter["id"]]
        services.import_moving(conn, [{"name": "Easter", "month": 4, "day": 5, "rule": "easter"}])
        services.import_calendar_spec(conn, spec)
        assert [e["id"] for e in services.calendar_events(conn, c["id"])] == [easter["id"]]
        assert len(services.day_events(conn, None, 3, 28, 2027)) == 1


def test_calendar_takes_the_place_of_old_ones(client):
    user = make_user()
    gem = {"name": "Geminids", "emoji": "🎆", "month": 12, "day": 14}
    peak = {"name": "Peak", "emoji": "🎆", "month": 12, "day": 14, "year": 2027}
    ecl = {"name": "Eclipse", "emoji": "🎆", "month": 8, "day": 2, "year": 2027}
    with db.connect() as conn:
        new, *_ = services.import_calendar_spec(conn, {"title": "Sky", "events": [gem]})
        old, *_ = services.import_calendar_spec(conn, {"title": "Sky 2027", "events": [peak, ecl]})
        moon, *_ = services.import_calendar_spec(conn, {"title": "Moon 2027", "events": [gem]})
        for c in (old, moon):
            services.set_subscription(conn, user, c["id"], True)
        services.set_calendar_like(conn, user, old["id"], True)
        merged = {"title": "Sky", "was": ["sky-2027"], "events": [gem, ecl]}
        for _ in range(2):  # and again: nothing left to do
            c, *_ = services.import_calendar_spec(conn, merged)
            m, *_ = services.import_calendar_spec(
                conn, {"title": "Moon", "was": ["moon-2027"], "events": [gem]}
            )
        assert (c["id"], c["likes"], c["event_count"]) == (new["id"], 1, 2)
        assert (m["id"], m["slug"], m["title"]) == (moon["id"], "moon", "Moon")
        assert {s["id"] for s in services.subscribed_calendars(conn, user)} == {new["id"], m["id"]}
        assert not conn.execute("SELECT 1 FROM events WHERE name = 'Peak'").fetchone()
    # old links and a watch holding the old id
    r = client.get("/calendar/sky-2027", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/calendar/sky"
    assert client.get("/calendar/moon-2027", follow_redirects=False).status_code == 301
    assert client.get(f"/api/calendars/{old['id']}/export.json").json()["calendar"] == "sky"


def test_drawing_follows_a_moving_event(monkeypatch):
    monkeypatch.setattr(art, "_manifest", lambda: {"01-19/blue-monday": ["events/blue", "🎆"]})
    monkeypatch.setattr(art, "_printed", lambda kind: frozenset({"events/blue"}))
    art._by_slug.cache_clear()
    e = {"owner_id": None, "slug": "blue-monday", "month": 1, "day": 18, "emoji": "🎆"}
    assert art.find({**e, "moves": 1}) == "events/blue"
    assert art.find({**e, "moves": 0}) is None
    art._by_slug.cache_clear()
