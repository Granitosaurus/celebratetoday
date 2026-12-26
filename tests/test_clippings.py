"""Clippings: everyone's default calendar, filled by the Clip button."""

import sqlite3
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import csrf, login_as, make_user
from test_flow import make_event, post

from celebratetoday import db, mastodon, services, ui
from celebratetoday.config import settings


def clippings(user):
    with db.read() as conn:
        c = services.clippings_calendar(conn, user)
        return c, [e["id"] for e in services.calendar_events(conn, c["id"])] if c else []


def api(client, method, event_id):
    return client.request(
        method, f"/api/events/{event_id}/clip", headers={"x-csrftoken": csrf(client)}
    )


def test_first_clip_makes_a_private_followed_calendar(client):
    alice, e = make_user(), make_event()
    login_as(client, alice)
    r = api(client, "POST", e["id"])
    assert r.status_code == 200
    c, ids = clippings(alice)
    assert r.json() == {
        "clipped": True,
        "calendar": {"title": "Clippings", "url": services.calendar_url(c)},
        "add_url": None,  # no other calendar to offer
    }
    assert ids == [e["id"]] and not c["is_public"] and c["emoji"] == "✂"
    with db.read() as conn:
        assert [x["id"] for x in services.subscribed_calendars(conn, alice)] == [c["id"]]
    assert api(client, "POST", e["id"]).status_code == 200  # again: no second one
    assert clippings(alice)[1] == [e["id"]]
    assert api(client, "DELETE", e["id"]).json()["clipped"] is False
    assert clippings(alice)[1] == []


def test_unclip_makes_no_calendar_and_unusable_events_are_refused(client):
    alice, bob = make_user(), make_user("bob@example.social")
    with db.connect() as conn:
        secret = services.create_event(
            conn, bob, {"name": "Bob's day", "emoji": "🎂", "month": 5, "day": 1}
        )
    login_as(client, alice)
    assert api(client, "DELETE", secret["id"]).json()["calendar"] is None
    assert api(client, "POST", secret["id"]).status_code == 404
    assert api(client, "POST", 99999).status_code == 404
    assert clippings(alice)[0] is None


def test_clip_needs_a_login_and_a_csrf_token(client):
    alice, e = make_user(), make_event()
    assert "/auth/login" in str(api(client, "POST", e["id"]).url)  # sent to log in
    r = post(client, "/clip", {"event_id": str(e["id"]), "on": "1"})  # as is an expired login
    assert (
        r.headers["location"].startswith("/auth/login?")
        and f"clip={e['id']}" in (r.headers["location"])
    )
    login_as(client, alice)
    assert client.post(f"/api/events/{e['id']}/clip").status_code == 403
    assert clippings(alice)[0] is None


def test_clip_form_without_javascript(client):
    alice, e = make_user(), make_event()
    login_as(client, alice)
    assert 'aria-pressed="false" data-on="Clipped"' in client.get(f"/e/{e['slug']}").text
    r = client.post(
        "/clip",
        data={"event_id": str(e["id"]), "on": "1", "_csrf_token": csrf(client)},
        headers={"referer": "http://testserver/events?view=all"},
        follow_redirects=False,
    )
    assert r.headers["location"] == f"/events?view=all#event-{e['id']}"
    page = client.get("/events?view=all").text
    assert "Clipped to Clippings." in page and 'class="toast alert alert-success"' in page
    assert f'class="event-card clipped" id="event-{e["id"]}"' in page
    post(client, "/clip", {"event_id": str(e["id"]), "on": "0"})
    assert clippings(alice)[1] == []


def test_other_calendars_stay_on_the_event_page(client):
    alice, e = make_user(), make_event()
    with db.connect() as conn:
        services.create_calendar(conn, alice, "Food days")
    login_as(client, alice)
    assert api(client, "POST", e["id"]).json()["add_url"] == f"/e/{e['slug']}#add-to"
    picker = client.get(f"/e/{e['slug']}").text.split('id="add-to"')[1].split("</form>")[0]
    assert "Food days" in picker and "Clippings" not in picker
    with db.read() as conn:  # first in every list of calendars
        assert services.user_calendars(conn, alice["id"])[0]["clippings"] == 1


def test_clippings_can_be_renamed_but_not_deleted(client):
    alice, e = make_user(), make_event()
    login_as(client, alice)
    api(client, "POST", e["id"])
    c, _ = clippings(alice)
    assert "Delete calendar" not in client.get(services.calendar_url(c) + "/edit").text
    post(client, f"/calendars/{c['id']}/delete", {})
    assert clippings(alice)[1] == [e["id"]]
    post(client, f"/calendars/{c['id']}/settings", {"title": "Scrapbook"})
    assert api(client, "POST", e["id"]).json()["calendar"]["title"] == "Scrapbook"


def test_named_in_the_language_of_the_visitor(client, tmp_path):
    ui.UI_DIR.joinpath("lt.json").write_text('{"strings": {"Clippings": "Iškarpos"}}')
    ui.catalog.cache_clear()
    alice, e = make_user(), make_event()
    login_as(client, alice)
    client.cookies.set("lang", "lt")
    api(client, "POST", e["id"])
    c, _ = clippings(alice)
    assert (c["title"], c["source_lang"], c["slug"]) == ("Iškarpos", "lt", "clippings")


def start_login(client, fake, clip):
    fake.accounts["token-for-abc"] = mastodon.RemoteAccount(
        remote_id="7", username="carol", display_name="Carol", avatar_url="",
        profile_url="https://example.social/@carol", created_at="2020-01-01T00:00:00Z",
    )  # fmt: skip
    r = client.post(
        "/auth/login",
        data={"instance": "example.social", "next": "/events", "clip": clip,
              "_csrf_token": csrf(client)},
        follow_redirects=False,
    )  # fmt: skip
    state = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
    return client.get(f"/auth/callback?code=abc&state={state}", follow_redirects=False)


def test_a_visitors_clip_survives_the_login(client, fake):
    e = make_event()
    page = client.get(f"/e/{e['slug']}").text
    assert "Start your own clippings" in page and f"clip={e['id']}" in page
    form = client.get(f"/auth/login?next=/events&clip={e['id']}").text
    assert form.count(f'name="clip" value="{e["id"]}"') == 2 and e["name"] in form
    assert start_login(client, fake, str(e["id"])).headers["location"] == "/events"
    with db.read() as conn:
        carol = conn.execute("SELECT * FROM users WHERE username = 'carol'").fetchone()
    assert clippings(carol)[1] == [e["id"]]
    assert "Clipped to Clippings." in client.get("/events").text


@pytest.mark.parametrize("clip", ["", "x", "99999", "٣"])
def test_a_bad_clip_does_not_stop_the_login(client, fake, clip):
    assert client.get("/auth/login", params={"clip": clip}).status_code == 200
    assert start_login(client, fake, clip).headers["location"] == "/events"


def test_the_login_link_clips_nothing_for_someone_logged_in(client):
    alice, e = make_user(), make_event()
    login_as(client, alice)
    client.get(f"/auth/login?next=/&clip={e['id']}")
    assert clippings(alice)[0] is None


def test_v9_database_gets_the_column(client):
    with db.connect() as conn:
        c = services.create_calendar(conn, make_user_in(conn), "Old one")
    with sqlite3.connect(settings.db_path) as conn:
        conn.execute("DROP INDEX calendars_clippings")
        conn.execute("ALTER TABLE calendars DROP COLUMN clippings")
        conn.execute("PRAGMA user_version = 9")
    db.init_db()
    with db.read() as conn:
        assert services.get_calendar(conn, c["id"])["clippings"] == 0


def make_user_in(conn):
    return services.upsert_user(
        conn, "example.social",
        mastodon.RemoteAccount("9", "dora", "Dora", "", "https://example.social/@dora", ""),
    )  # fmt: skip
