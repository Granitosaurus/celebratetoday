"""/mytoday and /mytoday.json: today in the calendars a user subscribed to."""

from conftest import csrf, login_as, logout, make_user

from celebratetoday import db, services

CHESS = {"name": "International Chess Day", "emoji": "♟", "month": 7, "day": 20}


def make_event(user=None, status="public", **kw):
    with db.connect() as conn:
        return services.create_event(conn, user, {**CHESS, **kw}, status=status)


def make_calendar(user, title, visibility, events):
    with db.connect() as conn:
        c = services.create_calendar(conn, user, title, "", "📅", visibility)
        services.add_calendar_events(conn, user, c["id"], [e["id"] for e in events])
        return services.get_calendar(conn, c["id"])


def post(client, path, data):
    return client.post(
        path, data=data, headers={"x-csrftoken": csrf(client, "/mytoday")}, follow_redirects=False
    )


def linked_token(client, user) -> str:
    link = client.post("/api/pebble/link").json()
    with db.connect() as conn:
        services.confirm_watch_link(conn, user, link["code"])
    return link["token"]


def test_mytoday_needs_login(client):
    r = client.get("/my", follow_redirects=False)
    assert r.status_code in (302, 303, 401)
    # the old addresses moved into /my
    r = client.get("/mytoday?day=07-20", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/my?day=07-20#today"
    assert (
        client.get("/my/calendars", follow_redirects=False).headers["location"]
        == "/calendars?tab=mine"
    )
    assert client.get("/mytoday.json").status_code == 401


def test_subscribe_from_page_and_see_today(client):
    alice, bob = make_user(), make_user("bob@example.social")
    chess = make_event()
    go = make_event(name="Go Day", emoji="⚫")
    games = make_calendar(bob, "Games", "unlisted", [chess, go])
    mine = make_calendar(alice, "Secret", "private", [chess])
    login_as(client, alice)
    page = client.get("/mytoday?day=07-20")
    assert page.status_code == 200 and "Follow a calendar below" in page.text
    assert post(client, "/mytoday/subscribe", {"calendar_id": games["id"]}).status_code in (
        302,
        303,
    )
    post(client, "/mytoday/subscribe", {"calendar_id": mine["id"]})
    page = client.get("/mytoday?day=07-20").text
    assert "International Chess Day" in page and "Go Day" in page and "Secret" in page
    data = client.get("/mytoday.json?date=2027-07-20").json()
    assert [c["id"] for c in data["calendars"]] == [games["id"], mine["id"]]
    # calendar order, then likes, then name; an event in both calendars is listed once
    assert [(e["name"], e["calendars"]) for e in data["events"]] == [
        ("Go Day", [games["id"]]),
        ("International Chess Day", [games["id"], mine["id"]]),
    ]
    r = client.get("/mytoday.json?date=2027-07-20")
    assert r.headers["cache-control"] == "private, no-store"
    # the calendar page shows it as followed now, and unfollowing works
    page = client.get(services.calendar_url(games)).text
    assert 'class="follow" aria-pressed="true"' in page and "Following" in page
    post(client, "/mytoday/unsubscribe", {"calendar_id": games["id"]})
    data = client.get("/mytoday.json?date=2027-07-20").json()
    assert [c["id"] for c in data["calendars"]] == [mine["id"]]


def test_cannot_subscribe_to_someone_elses_private_calendar(client):
    alice, bob = make_user(), make_user("bob@example.social", admin=True)
    secret = make_calendar(alice, "Secret", "private", [make_event()])
    with db.connect() as conn:
        try:
            services.set_subscription(conn, bob, secret["id"], True)
        except services.InputError:
            pass
        else:
            raise AssertionError("an admin must not subscribe to someone's private calendar")
    login_as(client, bob)
    assert client.get(f"/mytoday.json?calendars={secret['id']}").json()["missing"] == [secret["id"]]


def test_calendar_going_private_drops_out(client):
    alice, bob = make_user(), make_user("bob@example.social")
    c = make_calendar(bob, "Games", "unlisted", [make_event()])
    with db.connect() as conn:
        services.set_subscription(conn, alice, c["id"], True)
        services.update_calendar(
            conn, bob, c["id"], title="Games", blurb="", emoji_="", visibility="private"
        )
        assert services.subscribed_calendars(conn, alice) == []
    login_as(client, alice)
    assert client.get("/mytoday").status_code == 200


def test_linked_device_token(client):
    alice = make_user()
    secret = make_calendar(alice, "Secret", "private", [make_event()])
    with db.connect() as conn:
        services.set_subscription(conn, alice, secret["id"], True)
    token = linked_token(client, alice)
    logout(client)
    auth = {"authorization": f"Bearer {token}"}
    data = client.get("/mytoday.json?date=07-20", headers=auth).json()
    assert [e["name"] for e in data["events"]] == ["International Chess Day"]
    assert client.get("/mytoday.json", headers={"authorization": "Bearer nope"}).status_code == 401
    with db.connect() as conn:
        links = services.user_watch_links(conn, alice["id"])
    assert links[0]["last_used_at"]


def test_subscription_cap(client):
    alice = make_user()
    with db.connect() as conn:
        ids = [
            services.create_calendar(conn, alice, f"C{i}", "", "", "private")["id"]
            for i in range(services.MAX_SUBSCRIPTIONS + 1)
        ]
        for i in ids[:-1]:
            services.set_subscription(conn, alice, i, True)
        try:
            services.set_subscription(conn, alice, ids[-1], True)
        except services.InputError:
            pass
        else:
            raise AssertionError("over the cap")


def test_unknown_action_is_404(client):
    login_as(client, make_user())
    assert post(client, "/mytoday/explode", {"calendar_id": 1}).status_code == 404


def test_follow_and_unfollow_through_the_api(client):
    alice, bob = make_user(), make_user("bob@example.social")
    games = make_calendar(alice, "Games", "unlisted", [make_event()])
    login_as(client, bob)
    token = {"x-csrftoken": csrf(client)}
    r = client.post(f"/api/calendars/{games['id']}/follow", headers=token)
    assert r.status_code == 200 and r.json() == {"following": True}
    assert 'class="follow" aria-pressed="true"' in client.get(services.calendar_url(games)).text
    r = client.delete(f"/api/calendars/{games['id']}/follow", headers=token)
    assert r.json() == {"following": False}
    with db.connect() as conn:
        assert services.subscribed_calendars(conn, bob) == []
    # someone else's private calendar can't be followed
    secret = make_calendar(alice, "Secret", "private", [make_event(name="Hidden Day")])
    assert client.post(f"/api/calendars/{secret['id']}/follow", headers=token).status_code == 404


def test_my_today_is_a_carousel_and_a_list(client):
    alice = make_user()
    chess, go = make_event(), make_event(name="Go Day", emoji="⚫")
    c = make_calendar(alice, "Games", "private", [chess, go])
    with db.connect() as conn:
        services.set_subscription(conn, alice, c["id"], True)
    login_as(client, alice)
    page = client.get("/my?day=07-20").text
    assert page.count("data-cycle-item") == 2 and page.count('class="event-card') == 2
    assert "1 / 2" in page and "/my?day=07-20&amp;story=1#browse" in page
    card = page.split(f'id="event-{go["id"]}"')[1].split("</article>")[0]
    assert ">Games</a>" in card  # the calendar followed, though it is private
    assert "2 / 2" in client.get("/my?day=07-20&story=1").text
    assert "data-cycle-item" not in client.get("/my?day=07-21").text
