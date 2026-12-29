"""/calendars: the Public and Mine tabs."""

import re
import sqlite3

import pytest
from conftest import login_as, make_user
from test_flow import make_event, post

from celebratetoday import db, services


def test_mine_lists_everything_i_made_clippings_first(client):
    alice, bob, e = make_user(), make_user("bob@example.social"), make_event()
    with db.connect() as conn:
        services.set_clip(conn, alice, e["id"], True)
        services.create_calendar(conn, alice, "Secret days")
        services.create_calendar(conn, alice, "Link days", visibility="unlisted")
        services.create_calendar(conn, bob, "Bob days", visibility="unlisted")
    login_as(client, alice)
    page = client.get("/calendars?tab=mine").text
    main = page.split("<main")[1].split("</main>")[0]
    assert main.index(">Clippings<") < main.index(">Secret days<")
    assert ">Link days<" in main and "Bob days" not in main
    assert ">private<" in main and ">link only<" in main and "/calendar/secret-days/edit" in main
    assert "Press ✂ Clip" not in main and 'id="new-calendar"' in main
    assert 'name="robots" content="noindex' in page
    public = client.get("/calendars").text.split("<main")[1].split("</main>")[0]
    assert "Secret days" not in public and "Link days" not in public
    assert 'id="new-calendar"' not in public and "/calendars?tab=mine" in public


def test_mine_explains_clippings_before_the_first_clip_and_to_visitors(client):
    visitor = client.get("/calendars?tab=mine")
    assert visitor.status_code == 200 and 'id="new-calendar"' not in visitor.text
    assert "next=%2Fcalendars%3Ftab%3Dmine" in visitor.text or (
        "next=/calendars%3Ftab%3Dmine" in visitor.text
    )
    login_as(client, make_user())
    assert "Press ✂ Clip" in client.get("/calendars?tab=mine").text


def test_a_new_calendar_that_fails_comes_back_to_the_form(client):
    login_as(client, make_user())
    r = post(client, "/my/calendars", {"title": " "})
    assert r.headers["location"] == "/calendars?tab=mine#new-calendar"
    assert "/calendars?tab=mine" in client.get("/my").text


def test_calendars_filter_by_tag(client):
    ev = {"name": "Fox", "emoji": "🦊", "month": 10, "day": 1, "scope": "LT", "tags": "animals"}
    specs = [
        {"title": "Animals", "tag": "oftheday", "events": [ev]},
        {"title": "Moon", "tag": "sky", "events": [ev]},
        {"title": "Name Days: Lithuania", "events": [ev]},
        {"title": "Lithuania", "country": "LT", "events": [ev]},
        {"title": "Odds", "events": [ev]},
    ]
    bob = make_user("bob@example.social")
    with db.connect() as conn:
        for spec in specs:
            services.import_calendar_spec(conn, spec)
        mine = services.create_calendar(conn, bob, "Bob days")
        conn.execute("UPDATE calendars SET tag = 'sky' WHERE id = ?", (mine["id"],))
        assert services.get_calendar(conn, mine["id"])["shown_tag"] == ""  # site calendars only
        with pytest.raises(services.InputError):
            services.import_calendar_spec(conn, {"title": "X", "tag": "food", "events": []})

    def titles(query):
        main = client.get("/calendars" + query).text.split("<main")[1].split("</main>")[0]
        return set(re.findall(r'class="cal-link"[^>]*>([^<]+)<', main)), main

    everything, main = titles("")
    assert {s["title"] for s in specs} <= everything
    assert main.count('class="tag-chip" href="/calendars?tag=sky"') == 2  # the filter, the card
    assert titles("?tag=oftheday")[0] == {"Animals"}
    assert titles("?tag=sky")[0] == {"Moon"}
    assert titles("?tag=namedays")[0] == {"Name Days: Lithuania"}
    assert titles("?tag=national")[0] == {"Lithuania"}
    assert titles("?tag=nonsense")[0] == everything
    # sorting keeps the tag, and the other way round
    main = titles("?tag=sky&sort=newest")[1]
    assert 'name="tag" value="sky"' in main and "?tag=national&amp;sort=newest" in main


def test_the_calendar_tag_comes_with_an_upgrade(tmp_path):
    path = tmp_path / "old.sqlite3"
    db.init_db(path)
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE calendars DROP COLUMN tag")
        conn.execute("PRAGMA user_version = 13")
    db.init_db(path)
    with sqlite3.connect(path) as conn:
        assert "tag" in {r[1] for r in conn.execute("PRAGMA table_info(calendars)")}
