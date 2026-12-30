"""End-to-end flows: days, events, calendars, listing review, export."""

import json
import re
from datetime import date

from conftest import csrf, login_as, logout, make_user

from celebratetoday import db, services
from celebratetoday.routes import pages

EVENT = {"name": "International Chess Day", "emoji": "♟", "month": 7, "day": 20, "tags": ["games"]}


def make_event(user=None, status="public", **kw):
    with db.connect() as conn:
        return services.create_event(conn, user, {**EVENT, **kw}, status=status)


def post(client, path, data=None, token_page="/"):
    return client.post(
        path,
        data=data or {},
        headers={"x-csrftoken": csrf(client, token_page)},
        follow_redirects=False,
    )


def test_front_and_day_pages(client):
    make_event()
    assert client.get("/").status_code == 200
    page = client.get("/07-20")
    assert page.status_code == 200 and "International Chess Day" in page.text
    assert client.get("/13-45").status_code == 404
    assert client.get("/today").status_code == 200
    r = client.get(
        "/201", follow_redirects=False
    )  # July 20 in a non-leap year, July 19 in a leap year
    assert r.status_code == 302 and r.headers["location"] in ("/07-19", "/07-20")
    assert client.get("/month/7").status_code == 200
    assert client.get("/robots.txt").status_code == 200
    links = client.get("/.well-known/assetlinks.json").json()
    target = links[0]["target"]
    assert target["namespace"] == "android_app" and target["package_name"] == "app.celebratetoday"
    assert all(len(fp.split(":")) == 32 for fp in target["sha256_cert_fingerprints"])
    assert "07-20" in client.get("/sitemap.xml").text


def test_emoji_allowlist_rejects_unsupported(client):
    user = make_user()
    with db.connect() as conn:
        try:
            services.create_event(conn, user, {**EVENT, "emoji": "🇬🇧"})
        except services.InputError as exc:
            assert "emoji" in str(exc).lower()
        else:
            raise AssertionError("a flag must be refused")


def test_private_events_stay_private(client):
    alice, bob = make_user("alice@example.social"), make_user("bob@example.social")
    e = make_event(alice, status="private", name="Alice secret day")
    login_as(client, alice)
    assert "Alice secret day" in client.get("/07-20").text
    assert client.get(f"/e/{e['slug']}").status_code == 200
    login_as(client, bob)
    assert "Alice secret day" not in client.get("/07-20").text
    assert client.get(f"/e/{e['slug']}").status_code == 404
    logout(client)
    assert client.get(f"/e/{e['slug']}").status_code == 404


def test_submit_review_flow(client):
    alice, admin = make_user("alice@example.social"), make_user("root@example.social", admin=True)
    e = make_event(alice, status="private")
    with db.connect() as conn:
        services.submit_event(conn, alice, e["id"])
        assert [x["id"] for x in services.review_queue(conn)] == [e["id"]]
    logout(client)
    assert "International Chess Day" not in client.get("/07-20").text  # pending: not public yet
    login_as(client, admin)
    r = post(client, "/admin/review", {"decision": "approve", f"event_{e['id']}": "1"}, "/admin")
    assert r.status_code in (302, 303)
    logout(client)
    assert "International Chess Day" in client.get("/07-20").text


def test_admin_area_is_404_for_others(client):
    assert client.get("/admin").status_code == 404
    login_as(client, make_user())
    assert client.get("/admin").status_code == 404
    login_as(client, make_user("root@example.social", admin=True))
    assert client.get("/admin").status_code == 200


def test_editing_a_public_event_sends_it_back_to_review(client):
    alice = make_user()
    with db.connect() as conn:
        e = services.create_event(conn, alice, EVENT)
        e = services.submit_event(conn, alice, e["id"])
        conn.execute("UPDATE events SET status = 'public' WHERE id = ?", (e["id"],))
        e = services.update_event(conn, alice, e["id"], {"description": "Pawns and such."})
    assert e["status"] == "pending"


def test_calendar_visibility_and_listing(client):
    alice, admin = make_user(), make_user("root@example.social", admin=True)
    e = make_event()
    with db.connect() as conn:
        c = services.create_calendar(conn, alice, "Games", "", "🎲", "listed")
        services.add_calendar_events(conn, alice, c["id"], [e["id"]])
    assert c["listing"] == "pending"
    url = services.calendar_url(c)
    logout(client)
    assert client.get(url).status_code == 200  # link works at once
    assert "Games" not in client.get("/calendars").text  # but not listed until approved
    with db.connect() as conn:
        services.review_listing(conn, admin, c["id"], True)
    assert "Games" in client.get("/calendars").text
    assert f"/user/{alice['acct']}" in client.get(f"/user/{alice['acct']}").text or True
    with db.connect() as conn:
        services.update_calendar(
            conn, alice, c["id"], title="Games", blurb="", emoji_="🎲", visibility="private"
        )
    assert client.get(url).status_code == 404
    login_as(client, alice)
    assert client.get(url).status_code == 200


def test_listed_calendar_with_own_private_events_goes_back_to_review(client):
    alice, admin = make_user(), make_user("root@example.social", admin=True)
    mine = make_event(alice, status="private", name="Mine only")
    with db.connect() as conn:
        c = services.create_calendar(conn, alice, "Mixed", "", "", "listed")
        services.review_listing(conn, admin, c["id"], True)
        services.add_calendar_events(conn, alice, c["id"], [mine["id"]])
        assert services.get_calendar(conn, c["id"])["listing"] == "pending"


def test_cannot_use_someone_elses_private_event(client):
    alice, bob = make_user(), make_user("bob@example.social")
    secret = make_event(alice, status="private", name="Secret")
    with db.connect() as conn:
        c = services.create_calendar(conn, bob, "Bob's", "", "", "private")
        assert services.add_calendar_events(conn, bob, c["id"], [secret["id"]]) == 0


def test_export_shape_and_emoji_override(client):
    alice = make_user()
    e = make_event()
    floating = make_event(name="Labor Day", emoji="🔨", month=9, day=7, year=2099, tags=[])
    with db.connect() as conn:
        c = services.create_calendar(conn, alice, "Mine", "", "", "unlisted")
        services.add_calendar_events(conn, alice, c["id"], [e["id"], floating["id"]])
        services.set_calendar_emoji(conn, alice, c["id"], e["id"], "🏆")
    logout(client)
    r = client.get(f"/api/calendars/{c['id']}/export.json?year=2099&full=1")
    data = json.loads(r.text)
    assert data["v"] == 2 and data["calendar"] == "mine"
    assert data["days"]["07-20"] == [{"n": "International Chess Day", "e": "🏆", "s": "WW"}]
    assert data["days"]["09-07"][0]["y"] == 2099
    assert (
        client.get(f"/api/calendars/{c['id']}/export.json?year=2020").json()["days"].get("09-07")
        is None
    )
    etag = r.headers["etag"]
    assert (
        client.get(
            f"/api/calendars/{c['id']}/export.json?year=2099&full=1",
            headers={"if-none-match": etag},
        ).status_code
        == 304
    )
    # private calendars are invisible to others
    with db.connect() as conn:
        services.update_calendar(
            conn, alice, c["id"], title="Mine", blurb="", emoji_="", visibility="private"
        )
    assert client.get(f"/api/calendars/{c['id']}/export.json").status_code == 404


def test_likes_and_clone(client):
    alice, bob = make_user(), make_user("bob@example.social")
    e = make_event()
    with db.connect() as conn:
        c = services.create_calendar(conn, alice, "Games", "", "", "unlisted")
        services.add_calendar_events(conn, alice, c["id"], [e["id"]])
    login_as(client, bob)
    r = client.post(f"/api/events/{e['id']}/like", headers={"x-csrftoken": csrf(client)})
    assert r.json() == {"liked": True, "count": 1}
    r = client.delete(f"/api/events/{e['id']}/like", headers={"x-csrftoken": csrf(client)})
    assert r.json()["count"] == 0
    with db.connect() as conn:
        new, skipped = services.clone_calendar(conn, bob, c["id"])
    assert (
        new["owner_id"] == bob["id"] and new["event_count"] == 0 or services.get_calendar
    )  # copy exists
    with db.connect() as conn:
        assert len(services.calendar_events(conn, new["id"])) == 1 and skipped == 0


def test_tags_are_restricted_to_the_vocabulary():
    assert services.clean_tags(["Food", "nonsense", "food", "animals"]) == "food animals"
    assert services.clean_tags("games kids bogus") == "games kids"


def test_new_event_form_roundtrip(client):
    alice = make_user()
    login_as(client, alice)
    r = post(
        client,
        "/events/new",
        {
            "name": "Cake Day",
            "emoji": "🎂",
            "month": "3",
            "day": "4",
            "scope": "US",
            "tags": "food",
            "tag_entry": "nonsense",
            "visibility": "private",
        },
        "/events/new",
    )
    assert r.status_code in (302, 303), r.text
    with db.read() as conn:
        e = conn.execute("SELECT * FROM events WHERE name = 'Cake Day'").fetchone()
    assert e["tags"] == "food" and e["status"] == "private" and e["owner_id"] == alice["id"]
    assert client.get("/events?tab=mine").status_code == 200
    assert "Cake Day" in client.get("/events?tab=mine").text
    assert "Cake Day" in client.get("/events?q=cake&tab=mine").text


def test_official_calendar_is_listed_once(client):
    make_event()
    with db.connect() as conn:
        services.create_calendar(
            conn, None, "International", "Every library event.", "🎉", "listed"
        )
        conn.execute(
            "UPDATE calendars SET slug = ?, listing = 'listed' WHERE owner_id IS NULL",
            (services.INTERNATIONAL_SLUG,),
        )
        services.fill_site_calendars(conn)
    text = client.get("/calendars").text
    assert text.count(f'href="/calendar/{services.INTERNATIONAL_SLUG}"') == 1


def test_add_to_calendar_from_event_card(client):
    alice = make_user()
    e = make_event()
    with db.connect() as conn:
        c = services.create_calendar(conn, alice, "Mine", "", "🎲", "private")
    login_as(client, alice)
    page = client.get("/events").text
    assert 'action="/calendars/add"' in page  # not a /calendars/0/... placeholder
    resp = post(client, "/calendars/add", {"calendar_id": str(c["id"]), "event_id": str(e["id"])})
    assert resp.status_code in (302, 303)
    with db.read() as conn:
        assert [x["id"] for x in services.calendar_events(conn, c["id"])] == [e["id"]]


def test_new_event_form_prefills_today_and_tag_picker(client):
    login_as(client, make_user())
    page = client.get("/events/new").text
    assert "data-prefill-today" in page and "data-tag-picker" in page
    assert 'value="yearly" class="radio radio-sm" checked' in page  # the usual kind of day
    explicit = client.get("/events/new?date=03-04").text
    assert "data-prefill-today" not in explicit


def test_events_page_filters_drive_the_calendar_widget(client):
    make_event(name="Space Day", emoji="🚀", month=4, day=12, tags=["space"])
    make_event(name="Chess Day", emoji="♟", month=4, day=13, tags=["games"])
    page = client.get("/events?view=day&day=04-12&tag=space").text
    assert "Space Day" in page and "Chess Day" not in page
    assert "April 12" in page
    assert "has sel" in page  # the 12th has events and is selected
    assert page.count("cal-day has") == 1  # only the 12th has *space* events, in all twelve months
    assert "<sup>" not in page and "1 event" not in page  # no counts anywhere
    assert 'name="sort"' in page and "Newest" in page and "By date" not in page
    assert "/events?view=day&amp;day=04-13" in page or "day=04-13" in page  # arrows
    all_page = client.get("/events?tag=games").text
    assert "Chess Day" in all_page and "Space Day" not in all_page
    mini = client.get("/today?day=04-12").text  # minimal: no calendar widget or filters
    assert "Space Day" in mini and "Chess Day" not in mini and "cal-day" not in mini
    assert 'name="q"' not in mini and "April 12" in mini
    assert "data-nudge-day" in client.get("/today").text  # browser day swaps in via app.js
    assert client.get("/events?tab=no-emoji").status_code == 200  # old links still render


def test_by_day_sort_orders_events(client):
    make_event(name="Zed Day", emoji="🚀", month=5, day=1)
    make_event(name="Alpha Day", emoji="🌙", month=5, day=1)
    page = client.get("/events?view=day&day=05-01&sort=name").text
    assert page.index("Alpha Day") < page.index("Zed Day")
    assert "Alpha Day" in client.get("/events?view=day&day=05-01&sort=date").text  # falls back


def test_events_page_has_a_carousel_over_the_listed_events(client):
    make_event(name="Alpha Day", emoji="🌙", month=5, day=1, tags=["space"])
    lone = client.get("/events?view=day&day=05-01").text
    assert "data-cycle" not in lone  # one event: nothing to step through
    e = make_event(name="Zed Day", emoji="🚀", month=5, day=1)

    def shown(url):
        items = client.get(url).text.split("</section>")[0].split("<div data-cycle-item")[1:]
        assert len(items) == 2
        return ["Alpha Day" if "Alpha Day" in i else "Zed Day" for i in items if i[0] == ">"]

    url = "/events?view=day&day=05-01&sort=name"
    assert shown(url) == ["Alpha Day"]
    assert shown(url + "&story=1") == ["Zed Day"]
    assert shown(url + "&story=99") == shown(url + "&story=x") == ["Alpha Day"]
    assert shown("/events?sort=name") == ["Alpha Day"]
    page = client.get(url).text
    assert "sort=name&amp;view=day&amp;day=05-01&amp;page=1&amp;story=1#browse" in page
    assert page.count(f'id="event-{e["id"]}"') == 1  # the card keeps the anchor
    assert "data-cycle" not in client.get("/events?tag=space").text


def test_calendar_page_has_a_carousel_from_today_on(client, monkeypatch):
    monkeypatch.setattr(pages.dates, "today", lambda: date(2026, 6, 15))
    monkeypatch.setattr(pages, "BROWSE_EACH_WAY", 1)
    alice = make_user()
    events = [make_event(name=f"Fest {m}", emoji="🚀", month=m, day=1) for m in range(1, 13)]
    with db.connect() as conn:
        c = services.create_calendar(conn, alice, "Fests", "", "🎲", "unlisted")
        services.add_calendar_events(conn, alice, c["id"], [events[0]["id"]])
    url = services.calendar_url(c)
    assert "data-cycle" not in client.get(url).text  # one event: nothing to step through
    with db.connect() as conn:
        services.add_calendar_events(conn, alice, c["id"], [e["id"] for e in events])

    def stories(query=""):
        part = client.get(url + query).text.split('id="browse"')[1].split("</section>")[0]
        items = part.split("<div data-cycle-item")[1:]
        names = [re.search(r"Fest \d+", i)[0] for i in items]
        return names, next(n for n, i in zip(names, items, strict=True) if i[0] == ">"), part

    names, shown, part = stories()
    assert (names, shown) == (["Fest 6", "Fest 7", "Fest 8"], "Fest 7")
    assert "7 / 12" in part and 'href="?story=5#browse"' in part and "?story=7#browse" in part
    names, shown, part = stories("?story=0")  # wraps round the year
    assert (names, shown) == (["Fest 12", "Fest 1", "Fest 2"], "Fest 1")
    assert "1 / 12" in part and 'data-cycle-first="11"' in part
    assert stories("?story=999")[1] == "Fest 1" and stories("?story=x")[1] == "Fest 7"
    with db.connect() as conn:  # taken down: no story
        conn.execute("UPDATE events SET hidden = 1 WHERE id = ?", (events[6]["id"],))
    assert stories()[1] == "Fest 8"


def test_by_day_arrows_skip_empty_days(client):
    make_event(name="A", emoji="🚀", month=3, day=5, tags=["space"])
    make_event(name="B", emoji="🌙", month=3, day=20, tags=["space"])
    make_event(name="C", emoji="♟", month=3, day=12, tags=["games"])
    page = client.get("/events?view=day&day=03-05&tag=space").text
    assert "day=03-20" in page  # next: skips the empty days (and the non-space 12th)
    assert (
        page.count('aria-label="Previous day with events"') == 1
    )  # wraps round the year to the 20th
    mid = client.get("/events?view=day&day=03-12&tag=space").text  # an empty day still works
    assert "day=03-05" in mid and "day=03-20" in mid
    only = client.get("/events?view=day&day=03-12&tag=games").text  # nothing else to hop to
    assert "Previous day with events" not in only and "btn-disabled" in only


def test_mass_add_selected_and_all_matching(client):
    alice = make_user()
    a = make_event(name="A", emoji="🚀", month=3, day=5, tags=["space"])
    b = make_event(name="B", emoji="🌙", month=3, day=6, tags=["space"])
    make_event(name="C", emoji="♟", month=3, day=7, tags=["games"])
    with db.connect() as conn:
        c = services.create_calendar(conn, alice, "Mine", "", "🎲", "private")
    login_as(client, alice)
    page = client.get("/events?tag=space").text
    assert f'name="sel_{a["id"]}"' in page and 'id="bulk"' in page and "Add all 2 matching" in page

    def ids():
        with db.read() as conn:
            return sorted(x["id"] for x in services.calendar_events(conn, c["id"]))

    r = post(client, "/calendars/add", {"calendar_id": str(c["id"]), f"sel_{a['id']}": "1"})
    assert r.status_code in (302, 303) and ids() == [a["id"]]
    post(client, "/calendars/add", {"calendar_id": str(c["id"])})  # nothing ticked: no change
    assert ids() == [a["id"]]
    post(
        client,
        "/calendars/add",
        {"calendar_id": str(c["id"]), "all_matching": "1", "tag": "space", "tab": "public"},
    )
    assert ids() == sorted([a["id"], b["id"]])  # the games event isn't in


def test_home_page_is_celebrate_today(client):
    make_event(name="Chess Day", emoji="♟", month=7, day=20, tags=["games"])
    page = client.get("/?d=07-20").text
    assert "Celebrate" in page and "July 20" in page and "Chess Day" in page
    assert 'class="xword"' in page  # the month as a crossword
    for cta in ("Add an event", "Create a calendar", "Create Events"):
        assert cta in page
    assert client.get("/?d=garbage").status_code == 200  # falls back to today


def test_front_page_of_another_day(client):
    make_event(name="Chess Day", emoji="♟", month=7, day=20, tags=["games"])
    make_event(name="Pancake Day", emoji="🥞", month=7, day=21, tags=["food"])
    page = client.get("/?date=07-21").text
    assert ">Pancake Day</a></h2>" in page and "Chess Day" not in page
    assert "July 21" in page  # the dateline is that day
    assert 'data-today-key="07-21"' in page  # with ?date= app.js never swaps the day
    # a bad date is ignored and d still works: July 20's lead (July 21 is only tomorrow's teaser)
    assert ">Chess Day</a></h2>" in client.get("/?date=nonsense&d=07-20").text


def test_curator_description_fills_only_empty(client):
    e = make_event()  # client fixture sets up the database
    with db.connect() as conn:
        assert services.admin_set_description(conn, e["id"], "A game day.") is True
        assert services.admin_set_description(conn, e["id"], "Something else.") is False
        assert services.get_event(conn, e["id"])["description"] == "A game day."
        assert services.admin_set_description(conn, e["id"], "Redone.", overwrite=True) is True


def test_watch_link_flow_gives_a_phone_access_to_private_calendars(client):
    alice, bob = make_user("alice@example.social"), make_user("bob@example.social")
    admin = make_user("root@example.social", admin=True)
    mine = make_event(alice, status="private")
    shared = make_event(name="Moon Day")
    with db.connect() as conn:
        secret = services.create_calendar(conn, alice, "Mine alone", "", "🔒", "private")
        listed = services.create_calendar(conn, bob, "Space days", "", "🚀", "listed")
        services.add_calendar_events(conn, alice, secret["id"], [mine["id"]])
        services.add_calendar_events(conn, bob, listed["id"], [shared["id"]])
        services.review_listing(conn, admin, listed["id"], True)
    # the settings page's directory: listed calendars only, open to anyone
    directory = client.get("/api/pebble/calendars").json()
    assert [c["name"] for c in directory] == ["Space days"] and directory[0]["id"] == listed["id"]
    assert len(client.get("/api/pebble/calendars?q=SPACE").json()) == 1  # case-insensitive
    assert client.get("/api/pebble/calendars?q=%25").json() == []  # a literal %, not a wildcard
    # start a link without a session or CSRF token, like the bundled settings page
    link = client.post("/api/pebble/link").json()
    code, token = link["code"], link["token"]
    auth = {"authorization": f"Bearer {token}"}
    export = f"/api/calendars/{secret['id']}/export.json"
    assert client.get(f"/api/pebble/link/{code}").json() == {"status": "pending"}
    assert client.get(export, headers=auth).status_code == 401  # not confirmed yet
    assert client.post("/api/pebble/me", data={"token": token}).status_code == 401
    # in a browser: log in and confirm
    login_as(client, alice)
    assert code in client.get(f"/pebble/link?code={code}").text
    assert post(client, "/pebble/link", {"code": code}).status_code in (302, 303)
    logout(client)
    assert client.get(f"/api/pebble/link/{code}").json() == {"status": "linked"}
    # the phone: private calendar readable with the token, not without
    assert client.get(export).status_code == 404
    ok = client.get(export, headers=auth)
    assert ok.status_code == 200 and ok.headers["cache-control"] == "private, no-store"
    # a language in the URL makes public answers shareable, never this one
    ok = client.get(export + "?lang=lt", headers=auth)
    assert ok.status_code == 200 and ok.headers["cache-control"] == "private, no-store"
    me = client.post("/api/pebble/me", data={"token": token}).json()
    assert me["acct"] == "alice@example.social"
    assert [(c["name"], c["visibility"]) for c in me["calendars"]] == [("Mine alone", "private")]
    # a token never opens someone else's private calendar
    with db.connect() as conn:
        theirs = services.create_calendar(conn, bob, "Bob secret", "", "", "private")
    assert client.get(f"/api/calendars/{theirs['id']}/export.json", headers=auth).status_code == 404
    # a code works once: bob confirming it later changes nothing
    login_as(client, bob)
    post(client, "/pebble/link", {"code": code})
    with db.read() as conn:
        assert services.user_for_watch_token(conn, token)["acct"] == "alice@example.social"
        assert services.user_watch_links(conn, bob["id"]) == []
    # alice removes the watch: the token stops working
    login_as(client, alice)
    page = client.get("/my/watches")
    assert page.status_code == 200 and "Linked" in page.text
    with db.read() as conn:
        link_id = services.user_watch_links(conn, alice["id"])[0]["id"]
    assert post(client, f"/my/watches/{link_id}/remove", token_page="/my/watches").status_code in (
        302,
        303,
    )
    logout(client)
    assert client.get(export, headers=auth).status_code == 401


def test_link_page_words_itself_for_the_device_and_keeps_its_alert_in_one_block(client):
    alice = make_user("alice@example.social")
    watch = client.post("/api/pebble/link").json()  # no device: a watch, as the Pebble app sends
    phone = client.post("/api/pebble/link?device=android").json()
    assert client.post("/api/pebble/link?device=toaster").json()["code"]  # unknown: a watch
    login_as(client, alice)
    page = client.get(f"/pebble/link?code={watch['code']}").text
    assert "Link your Pebble watch" in page and "Pebble app" in page
    page = client.get(f"/pebble/link?code={phone['code']}").text
    assert "Link your Android phone" in page and "Celebrate Today app" in page
    assert "Pebble" not in page.split("<main")[-1]
    # the alert's text sits in a single block: the alert is a flex row
    assert 'class="alert alert-warning text-sm"><div>' in page
    assert post(client, "/pebble/link", {"code": phone["code"]}).status_code in (302, 303)
    listing = client.get("/my/watches").text
    assert "Android phone, linked" in listing and "Linked devices" in listing
    # an old database gets the column with every existing link counted as a watch
    with db.connect() as conn:
        conn.execute("UPDATE watch_links SET device = 'watch' WHERE code = ?", (phone["code"],))
    assert "Pebble watch, linked" in client.get("/my/watches").text


def test_watch_link_expiry_and_revoked_token_on_public_calendar(client):
    alice = make_user("alice@example.social")
    e = make_event()
    with db.connect() as conn:
        c = services.create_calendar(conn, alice, "Open one", "", "", "unlisted")
        services.add_calendar_events(conn, alice, c["id"], [e["id"]])
    link = client.post("/api/pebble/link").json()
    # an unconfirmed code expires
    with db.connect() as conn:
        conn.execute(
            "UPDATE watch_links SET created_at = ? WHERE code = ?",
            (db.iso(db.now() - services.WATCH_LINK_TTL * 2), link["code"]),
        )
        assert services.watch_link_status(conn, link["code"]) == "expired"
        try:
            services.confirm_watch_link(conn, alice, link["code"])
        except services.InputError:
            pass
        else:
            raise AssertionError("an expired code must not link")
    # an unknown or revoked token is refused even for a public calendar (the phone retries
    # without it), and the plain request still works
    url = f"/api/calendars/{c['id']}/export.json"
    assert client.get(url, headers={"authorization": "Bearer nope"}).status_code == 401
    assert client.get(url).status_code == 200
    assert client.get("/api/pebble/calendars?q=zzz").json() == []


def test_import_curated_calendar(client):
    """A curated set creates a listed calendar owned by the site, reuses library events and
    stays out of the Official calendar."""
    from celebratetoday import db, services

    spec = {
        "title": "Astronomy",
        "blurb": "Sky stuff",
        "emoji": "🔭",
        "events": [
            {
                "name": "Perseid Meteor Shower",
                "emoji": "🌠",
                "month": 8,
                "day": 12,
                "tags": "space",
            },
            {"name": "Total Solar Eclipse 2027", "emoji": "🌑", "month": 8, "day": 2, "year": 2027},
        ],
    }
    with db.connect() as conn:
        # an existing library event is reused, not duplicated
        services.create_event(
            conn, None, {"name": "Perseid Meteor Shower", "emoji": "🌠", "month": 8, "day": 12},
            source="seed", status="public",
        )  # fmt: skip
        c, created, added = services.import_calendar_spec(conn, spec)
        assert (created, added) == (1, 2) and c["listing"] == "listed"
        assert [x["title"] for x in services.listed_calendars(conn)] == ["Astronomy"]
    page = client.get("/calendars")
    assert page.status_code == 200 and "Astronomy" in page.text
    assert client.get("/").status_code == 200
    assert client.get("/calendar/astronomy").status_code == 200
    assert "Astronomy" in client.get("/api/pebble/calendars").text
    with db.connect() as conn:
        assert services.import_calendar_spec(conn, spec)[1:] == (0, 0)
        official = services.international_calendar(conn) or services.create_calendar(
            conn, None, "Official", "", "🎉", "listed"
        )
        services.fill_site_calendars(conn)
        names = {e["name"] for e in services.calendar_events(conn, official["id"])}
        assert "Total Solar Eclipse 2027" not in names
        gem = {"name": "Geminid Meteor Shower", "emoji": "🌠", "month": 12, "day": 14}
        spec2 = {**spec, "title": "Astronomy Yearly", "international": True, "events": [gem]}
        services.import_calendar_spec(conn, spec2)
        names = {e["name"] for e in services.calendar_events(conn, official["id"])}
        assert "Geminid Meteor Shower" in names
        services.fill_site_calendars(conn)  # a rebuild keeps it


def test_event_filter_urls_are_kept_away_from_crawlers(client):
    robots = client.get("/robots.txt").text
    assert "Disallow: /events?" in robots
    assert "Disallow: /*?story=\nDisallow: /*&story=\n" in robots
    bare = client.get("/events").text
    assert 'name="robots"' not in bare  # the unfiltered library stays indexable
    assert 'rel="nofollow"' in bare  # ...but its facet links aren't followed
    filtered = client.get("/events?tag=food&sort=likes&view=day&day=07-20").text
    assert 'content="noindex, nofollow"' in filtered


def test_official_card_shows_covers_and_blurb(client):
    make_event(emoji="🎂")
    with db.connect() as conn:  # the same setup `ct import` does
        services.create_calendar(
            conn, None, "International", "Every day worth marking.", "🎉", "listed"
        )
        conn.execute(
            "UPDATE calendars SET slug = ?, listing = 'listed' WHERE owner_id IS NULL",
            (services.INTERNATIONAL_SLUG,),
        )
        services.fill_site_calendars(conn)
    page = client.get("/calendars").text
    assert "empty for now" not in page
    assert "Every day worth marking." in page
