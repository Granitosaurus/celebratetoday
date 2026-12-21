"""Site calendars by scope: International Days holds the worldwide events, each country its own
calendar (national days + public holidays tagged `holiday`); the front page's three-up row steps
through the country calendars with something on the day."""

import json
from pathlib import Path

SEED = Path(__file__).parent.parent / "seed"
LT_SPEC = json.loads((SEED / "calendars" / "holidays-lt.json").read_text())


def _ev(name, month, day, scope, emoji="🎈", tags="food"):
    return {"name": name, "emoji": emoji, "month": month, "day": day, "year": None,
            "scope": scope, "tags": tags}  # fmt: skip


def _names(conn, c):
    from celebratetoday import services

    return sorted(e["name"] for e in services.calendar_events(conn, c["id"]))


def test_events_sorted_by_scope(client):
    from celebratetoday import db, services

    with db.connect() as conn:
        mk = services.create_event
        pizza = mk(conn, None, _ev("National Pizza Day", 2, 9, "US"), status="public")
        mk(conn, None, _ev("Chess Day", 7, 20, "WW"), status="public")
        mk(conn, None, _ev("Pancake Day", 2, 17, "GB"), status="public")
        mk(conn, None, _ev("Army Day", 1, 15, "IN", tags="military"), status="public")
        intl = services.ensure_international(conn)
        # an International built before the split, with an emoji override on the US day
        conn.execute(
            "INSERT INTO calendar_events (calendar_id, event_id, created_at, emoji)"
            " VALUES (?, ?, '2026-01-01', '🍕')",
            (intl["id"], pizza["id"]),
        )
        added = services.fill_site_calendars(conn)
        assert added == {"international": 1, "united-kingdom": 1, "united-states": 1}
        assert _names(conn, intl) == ["Chess Day"]
        us = services.country_calendar(conn, "US")
        assert (us["title"], us["slug"], us["emoji"]) == ("United States", "united-states", "🗽")
        assert services.is_listed(us)
        assert [e["shown_emoji"] for e in services.calendar_events(conn, us["id"])] == ["🍕"]
        assert _names(conn, services.country_calendar(conn, "GB")) == ["Pancake Day"]
        assert services.country_calendar(conn, "IN") is None  # military days stay out
        assert services.fill_site_calendars(conn) == {}  # idempotent


def test_old_site_calendars_are_renamed_in_place(client):
    from celebratetoday import db, services

    with db.connect() as conn:
        old = {
            title: services.create_calendar(conn, None, title, "old", "🎉", "listed")
            for title in ("Official", "US Days", "Lithuania Public Holidays")
        }
        services.save_translation(
            conn, calendar_id=old["Official"]["id"], field="title", lang="lt",
            text="Oficialus", status="approved",
        )  # fmt: skip
        services.fill_site_calendars(conn)
        intl = services.international_calendar(conn)
        assert intl["id"] == old["Official"]["id"] and intl["title"] == "International Days"
        assert services.country_calendar(conn, "US")["id"] == old["US Days"]["id"]
        lt = services.country_calendar(conn, "LT")
        assert (lt["id"], lt["slug"]) == (old["Lithuania Public Holidays"]["id"], "lithuania")
        assert not conn.execute(
            "SELECT 1 FROM translations WHERE calendar_id = ?", (intl["id"],)
        ).fetchone()  # the translation was of "Official"
        # the spec now lands in the same calendar
        c, _, _ = services.import_calendar_spec(conn, LT_SPEC)
        assert c["id"] == lt["id"] and c["title"] == "Lithuania"
    assert client.get("/calendar/international").status_code == 200
    assert client.get("/calendar/official").status_code == 404


def test_country_spec_keeps_national_days_and_tags_holidays(client):
    from celebratetoday import db, services

    with db.connect() as conn:
        new_year = services.create_event(
            conn, None, _ev("New Year's Day", 1, 1, "WW", "🎆", "culture"), status="public"
        )
        stork = services.create_event(
            conn, None, _ev("Stork Day", 3, 25, "LT", "🐦", "animals"), status="public"
        )
        c, _, _ = services.import_calendar_spec(conn, LT_SPEC)
        assert c["country"] == "LT" and c["title"] == "Lithuania"
        names = _names(conn, c)
        assert "Stork Day" in names and "Lithuanian Statehood Day" in names
        tags = conn.execute("SELECT tags FROM events WHERE id = ?", (new_year["id"],)).fetchone()
        assert tags["tags"].split()[0] == "holiday"  # a reused library event is marked too
        assert "holiday" not in services.get_event(conn, stork["id"])["tags"].split()
        # re-importing keeps the national day the spec doesn't list
        assert services.import_calendar_spec(conn, LT_SPEC)[1:] == (0, 0)
        assert "Stork Day" in _names(conn, c)


def test_front_row_starts_with_the_language_country(client):
    from celebratetoday import db, services

    with db.connect() as conn:
        for name, d in (("National A Day", 24), ("National B Day", 24), ("National C Day", 21)):
            services.create_event(conn, None, _ev(name, 12, d, "US"), status="public")
        services.fill_site_calendars(conn)
        lt = services.import_calendar_spec(conn, LT_SPEC)[0]
        slugs = lambda m, d, lang: [  # noqa: E731
            r["calendar"]["slug"] for r in services.front_row(conn, m, d, 2026, lang)
        ]
        assert slugs(12, 24, "en") == ["united-states", "lithuania"]
        assert slugs(12, 24, "lt") == ["lithuania", "united-states"]
        assert slugs(12, 21, "lt") == ["united-states"]  # Lithuania has nothing that day
        assert slugs(12, 30, "en") == []
        row = services.front_row(conn, 12, 21, 2026, "en")[0]
        assert [e["name"] for e in row["events"]] == ["National C Day"]

    page = client.get("/?date=12-24").text
    assert 'data-row-set="united-states"' in page
    assert f'data-row-set="{lt["slug"]}" hidden' in page and "row=lithuania#row" in page
    page = client.get("/?date=12-24&row=lithuania").text
    assert 'data-row-set="united-states" hidden' in page
    lt_page = client.get("/lt/?date=12-24").text  # Lithuanian: Lithuania first
    assert 'data-row-set="lithuania">' in lt_page
    assert 'data-row-set="united-states" hidden' in lt_page
