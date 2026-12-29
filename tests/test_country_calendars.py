"""Site calendars by scope: International Days holds the worldwide events, each country its own
calendar (national days + public holidays tagged `holiday`); the front page's three-up row steps
through the country calendars with something on the day."""

import json
import re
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
        for d in (24, 21):  # International has something, so the row keeps every country
            services.create_event(conn, None, _ev(f"World Day {d}", 12, d, "WW"), status="public")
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


def test_religious_days_only_in_country_calendars(client):
    from celebratetoday import db, services

    with db.connect() as conn:
        mk = services.create_event
        mk(conn, None, _ev("Diwali", 11, 8, "WW", "🪔", "faith culture"), status="public")
        mk(conn, None, _ev("Vesak Day", 5, 12, "WW", "🪷", "culture"), status="public")  # name
        mk(conn, None, _ev("Saint Casimir's Day", 3, 4, "LT", "🌸", "faith"), status="public")
        mk(conn, None, _ev("King's Birthday", 6, 1, "GB", "🎂", "culture"), status="public")
        chess = mk(conn, None, _ev("Chess Day", 7, 20, "WW"), status="public")
        intl = services.ensure_international(conn)
        conn.execute(  # added by hand: curate takes it out again
            "INSERT INTO calendar_events (calendar_id, event_id, created_at)"
            " SELECT ?, id, '2026-01-01' FROM events WHERE name = 'Diwali'",
            (intl["id"],),
        )
        services.fill_site_calendars(conn)
        assert [e["id"] for e in services.calendar_events(conn, intl["id"])] == [chess["id"]]
        assert _names(conn, services.country_calendar(conn, "LT")) == ["Saint Casimir's Day"]
        assert services.country_calendar(conn, "GB") is None  # royal days stay out everywhere


def test_official_military_and_political_days_stay_in_their_country(client):
    from celebratetoday import db, services

    with db.connect() as conn:
        mk = services.create_event
        mk(
            conn,
            None,
            _ev("Armed Forces Day", 11, 23, "LT", "🎖", "holiday military"),
            status="public",
        )
        mk(conn, None, _ev("Tank Day", 9, 15, "LT", "🛡", "military"), status="public")
        mk(conn, None, _ev("Party Day", 4, 2, "LT", "🗳", "politics"), status="public")
        mk(conn, None, _ev("Peace Day", 9, 21, "WW", "🕊", "holiday politics"), status="public")
        mk(conn, None, _ev("Holocaust Remembrance Day", 1, 27, "WW", "🕯", "history rights"),
           status="public")  # fmt: skip
        services.fill_site_calendars(conn)
        assert _names(conn, services.country_calendar(conn, "LT")) == ["Armed Forces Day"]
        # remembrance stays; International never takes political days, official or not
        assert _names(conn, services.international_calendar(conn)) == ["Holocaust Remembrance Day"]


def test_front_page_falls_back_to_the_visitors_country(client):
    from celebratetoday import db, services

    with db.connect() as conn:
        mk = services.create_event
        mk(conn, None, {**_ev("Chess Day", 7, 20, "WW"), "description": "Play."}, status="public")
        mk(conn, None, {**_ev("National Cocoa Day", 12, 13, "US"), "description": "Sip."},
           status="public")  # fmt: skip
        services.fill_site_calendars(conn)
        lt = services.import_calendar_spec(conn, LT_SPEC)[0]
        front = services.front_page(conn, None, 12, 13, 2026, "en")
        assert front["lead"]["name"] == "Cocoa Day"
        assert front["stories_calendar"]["slug"] == "united-states"
        assert "united-states" not in [r["calendar"]["slug"] for r in front["row"]]
        # Lithuanian visitors get Lithuania; with nothing there, the first country in the row
        front = services.front_page(conn, None, 12, 24, 2026, "lt")
        assert front["stories_calendar"]["id"] == lt["id"]
        front = services.front_page(conn, None, 12, 13, 2026, "lt")
        assert front["stories_calendar"]["slug"] == "united-states"
        # International wins whenever it has something
        front = services.front_page(conn, None, 7, 20, 2026, "en")
        assert front["stories_calendar"] is None and front["lead"]["name"] == "Chess Day"
    page = client.get("/?date=12-13").text
    assert (
        'href="/calendar/united-states"' in page
        and "Cocoa Day" in page
        and "National Cocoa" not in page
    )


def test_short_country_row_is_filled_with_invitations(client):
    from celebratetoday import db, services

    with db.connect() as conn:
        services.create_event(conn, None, _ev("World Day", 10, 1, "WW"), status="public")
        services.create_event(conn, None, _ev("Pasillo Day", 10, 1, "EC"), status="public")
        services.create_event(conn, None, _ev("Tea Day", 10, 1, "GB"), status="public")
        services.create_event(conn, None, _ev("Scone Day", 10, 1, "GB"), status="public")
        services.fill_site_calendars(conn)
    page = client.get("/?date=10-01").text
    row = page.split('id="row"')[1].split("</section>")[0]
    ecuador = row.split('data-row-set="ecuador"')[1].split("data-row-set=")[0]
    uk = row.split('data-row-set="united-kingdom"')[1]
    # one event: a country invitation and a generic one; two events: only the country one
    assert ecuador.count("story-cta") == 2 and "/events/new?date=10-01&amp;country=EC" in ecuador
    assert uk.count("story-cta") == 1 and "country=GB" in uk


def test_new_event_form_takes_the_country(client):
    from conftest import login_as, make_user

    login_as(client, make_user())
    assert 'value="LT" selected' in client.get("/events/new?date=10-01&country=lt").text
    assert (
        "selected"
        not in client.get("/events/new?date=10-01&country=zz")
        .text.split('name="scope"')[1]
        .split("</select>")[0]
    )


def test_of_the_day_cards_step_through_the_day(client):
    from celebratetoday import db, services

    spec = {"title": "Animals", "blurb": "", "emoji": "🐾",
            "events": [_ev(n, 10, 1, "WW", e, "animals") for n, e in
                       (("Fox", "🦊"), ("Owl", "🦉"), ("Bee", "🐝"))]}  # fmt: skip
    with db.connect() as conn:
        services.import_calendar_spec(conn, spec)
    page = client.get("/?date=10-01").text
    assert "1 / 3" in page and "feat=animals.1#feat-animals" in page
    assert page.split('id="feat-animals"')[1].count("data-cycle-item hidden") == 2
    assert "2 / 3" in client.get("/?date=10-01&feat=animals.1").text
    assert "1 / 3" in client.get("/?date=10-01&feat=animals.9").text  # out of range: first
    assert 'class="masthead-title"><a href="/">' in page


def test_country_and_name_day_ads_lead_to_their_tag(client):
    from celebratetoday import db, services

    with db.connect() as conn:
        services.import_calendar_spec(conn, LT_SPEC)
        for country, cc in (("Lithuania", "LT"), ("Latvia", "LV")):
            services.import_calendar_spec(
                conn, {"title": f"Name Days: {country}", "events": [_ev(f"Ona {cc}", 10, 1, cc)]}
            )
    ads = client.get("/?date=10-01").text.split('class="classifieds"')[1]
    assert 'class="ad" href="/calendars?tag=national"' in ads
    assert 'class="ad" href="/calendars?tag=namedays"' in ads


def test_of_the_day_row_goes_round(client):
    from celebratetoday import db, services

    titles = ["Animals", "Fruit", "Mushrooms", "Flowers", "Emoji", "Cities"]

    def order(query):
        page = client.get("/?date=10-01" + query).text
        return re.findall(r'class="feature" id="feat-([a-z]+)"', page), page

    with db.connect() as conn:
        for t in titles[:4]:
            events = [_ev(f"{t} {n}", 10, 1, "WW", "🦊", "animals") for n in (1, 2)]
            services.import_calendar_spec(
                conn, {"title": t, "blurb": "", "emoji": "🐾", "events": events}
            )
    assert "data-feats-step" not in order("")[1]  # all four fit
    with db.connect() as conn:
        for t in titles[4:]:
            services.import_calendar_spec(
                conn,
                {"title": t, "blurb": "", "emoji": "🐾",
                 "events": [_ev(f"{t} 1", 10, 1, "WW", "🦊", "animals")]},
            )  # fmt: skip
    slugs = [t.lower() for t in titles]
    shown, page = order("")
    assert shown == slugs
    assert "4 / 6" in page and 'href="/calendars?tag=oftheday"' in page
    assert "?date=10-01&amp;feats=cities#feats" in page  # back from the first: the last
    assert "?date=10-01&amp;feats=fruit#feats" in page
    shown, page = order("&feats=cities")
    assert shown == ["cities", *slugs[:5]]
    assert "?date=10-01&amp;feats=animals#feats" in page
    # a card's own arrows keep the row where it is
    assert "?date=10-01&amp;feats=cities&amp;feat=animals.1#feat-animals" in page
    assert order("&feats=nonsense")[0] == slugs


def test_todays_stories_step_in_place(client):
    from celebratetoday import db, services

    with db.connect() as conn:
        for name in ("Tea Day", "Owl Day", "Hat Day"):
            services.create_event(conn, None, _ev(name, 10, 1, "WW"), status="public")
        services.create_event(conn, None, _ev("Scone Day", 10, 1, "GB"), status="public")
        services.fill_site_calendars(conn)

    def lead(query):
        page = client.get("/?date=10-01" + query).text
        return page.split('id="lead"')[1].split("</section>")[0]

    first = lead("")
    assert "1 / 3" in first and first.count("data-cycle-item hidden") == 2
    assert "Scone Day" not in first  # another calendar's: it has the row below
    assert "International Days</span>" in first
    assert first.count("data-cycle-pick=") == 3 and first.count('aria-current="true"') == 1
    # the links work without JavaScript and keep the day
    assert "?date=10-01&amp;story=1#lead" in first and "?date=10-01&amp;story=2#lead" in first
    second = lead("&story=1")
    assert "2 / 3" in second
    assert second.split('aria-current="true"')[0].count("data-cycle-pick=") == 2
    for bad in ("9", "-1", "x", "²", "9" * 5000):
        assert "1 / 3" in lead(f"&story={bad}")


def test_a_single_story_has_no_arrows_or_list(client):
    from celebratetoday import db, services

    with db.connect() as conn:
        services.create_event(conn, None, _ev("Tea Day", 10, 1, "WW"), status="public")
        services.fill_site_calendars(conn)
    lead = client.get("/?date=10-01").text.split('id="lead"')[1].split("</section>")[0]
    assert "Tea Day" in lead
    assert "data-cycle-step" not in lead and "data-cycle-pick" not in lead


def test_shown_name_drops_national():
    from celebratetoday import services

    def shown(name, scope="US", status="public"):
        return services.shown_name({"name": name, "scope": scope, "status": status})

    assert shown("National Pizza Day") == "Pizza Day"
    assert shown("National Day of Mourning", "DE") == "Day of Mourning"
    assert shown("National Holiday Lights Day") == "Holiday Lights Day"
    assert shown("National do a Grouch a Favor Day") == "Do a Grouch a Favor Day"
    assert shown("National National Boss/Employee Exchange Day") == "Boss/Employee Exchange Day"
    for name, scope in (
        ("National Day", "SG"), ("National Day (Brunei)", "BN"), ("National Day of Monaco", "MC"),
        ("National Anthem Day", "US"), ("National Geographic Day", "WW"), ("National park", "WW"),
        ("International Chess Day", "WW"), ("Sami National Day", "NO"),
    ):  # fmt: skip
        assert shown(name, scope) == name
    assert shown("National Pizza Day", status="private") == "National Pizza Day"  # as typed
