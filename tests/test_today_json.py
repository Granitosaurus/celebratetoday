"""/today.json: one day's events across public calendars, for a phone widget."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from conftest import make_user

from celebratetoday import db, services

CHESS = {"name": "International Chess Day", "emoji": "♟", "month": 7, "day": 20}


def make_event(user=None, status="public", **kw):
    with db.connect() as conn:
        return services.create_event(conn, user, {**CHESS, **kw}, status=status)


def make_calendar(user, title, visibility, events, official=False):
    with db.connect() as conn:
        if official:
            c = services.create_calendar(conn, None, "International", "", "🎉", "unlisted")
        else:
            c = services.create_calendar(conn, user, title, "", "📅", visibility)
        if official:
            conn.execute(
                "INSERT INTO calendar_events (calendar_id, event_id, created_at)"
                " SELECT ?, id, ? FROM events WHERE id IN ({})".format(
                    ",".join(str(e["id"]) for e in events)
                ),
                (c["id"], db.iso(db.now())),
            )
        else:
            services.add_calendar_events(conn, user, c["id"], [e["id"] for e in events])
        return services.get_calendar(conn, c["id"])


def test_defaults_to_official_and_shape(client):
    chess = make_event()
    make_event(name="Lonely Day", emoji="🎈")  # in the library, not in Official
    official = make_calendar(None, "Official", "unlisted", [chess], official=True)
    r = client.get("/today.json?date=2027-07-20")
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "*"
    assert "public" in r.headers["cache-control"]
    data = r.json()
    assert data["v"] == 1 and data["date"] == "2027-07-20" and data["label"] == "July 20"
    assert data["url"] == "http://testserver/07-20"
    assert data["calendars"] == [
        {
            "id": official["id"],
            "name": "International",
            "emoji": "🎉",
            "url": "http://testserver/calendar/international",
        }
    ]
    assert data["events"] == [
        {
            "id": chess["id"],
            "name": "International Chess Day",
            "emoji": "♟",
            "scope": "WW",
            "description": "",
            "url": f"http://testserver/e/{chess['slug']}",
            "calendars": [official["id"]],
        }
    ]
    assert "missing" not in data
    etag = r.headers["etag"]
    again = client.get("/today.json?date=2027-07-20", headers={"if-none-match": etag})
    assert again.status_code == 304


def test_no_official_calendar_is_an_empty_day(client):
    data = client.get("/today.json?date=07-20").json()
    assert data["calendars"] == [] and data["events"] == []


def test_several_calendars_dedupe_and_order(client):
    alice = make_user()
    chess = make_event()
    go = make_event(name="Go Day", emoji="⚫")
    a = make_calendar(alice, "Games", "unlisted", [chess, go])
    b = make_calendar(alice, "Chess", "listed", [chess])
    with db.connect() as conn:
        services.set_calendar_emoji(conn, alice, b["id"], chess["id"], "🏆")
    data = client.get(f"/today.json?date=2027-07-20&calendars={b['id']},{a['id']}").json()
    assert [c["id"] for c in data["calendars"]] == [b["id"], a["id"]]
    # Chess Day once, with the first calendar's emoji and both ids; then Games' own events
    assert [(e["name"], e["emoji"], e["calendars"]) for e in data["events"]] == [
        ("International Chess Day", "🏆", [b["id"], a["id"]]),
        ("Go Day", "⚫", [a["id"]]),
    ]


def test_private_and_unknown_calendars_are_missing_not_errors(client):
    alice = make_user()
    chess = make_event()
    mine = make_calendar(alice, "Mine", "private", [chess])
    shared = make_calendar(alice, "Shared", "unlisted", [chess])
    data = client.get(f"/today.json?date=07-20&calendars={mine['id']},999,{shared['id']}").json()
    assert [c["id"] for c in data["calendars"]] == [shared["id"]]
    assert data["missing"] == [mine["id"], 999]
    assert len(data["events"]) == 1


def test_floating_and_hidden_events(client):
    alice = make_user()
    once = make_event(name="Labor Day", emoji="🔨", month=9, day=7, year=2027)
    hidden = make_event(name="Gone Day", emoji="👻", month=9, day=7)
    c = make_calendar(alice, "Mine", "unlisted", [once, hidden])
    with db.connect() as conn:
        services.set_event_hidden(conn, hidden["id"], True)
    url = f"/today.json?calendars={c['id']}&date="
    assert [e["name"] for e in client.get(url + "2027-09-07").json()["events"]] == ["Labor Day"]
    assert client.get(url + "2028-09-07").json()["events"] == []


def test_time_zone_picks_the_local_day(client):
    for tz in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):  # UTC+14 and UTC-11
        data = client.get(f"/today.json?tz={tz}").json()
        assert data["date"] == datetime.now(ZoneInfo(tz)).date().isoformat()
    utc = datetime.now(UTC).date()
    assert client.get("/today.json").json()["date"] in (
        utc.isoformat(),
        (utc + timedelta(days=1)).isoformat(),  # the clock ticked over midnight mid-test
    )
    # MM-DD takes the year from the time zone's today
    year = datetime.now(ZoneInfo("Asia/Bangkok")).year
    assert client.get("/today.json?date=12-24&tz=Asia/Bangkok").json()["date"] == f"{year}-12-24"


def test_bad_input_is_400(client):
    for query in (
        "tz=Mars/Olympus",
        "tz=../../etc/passwd",
        "date=2027-02-30",
        "date=13-01",
        "date=yesterday",
        "date=2027-02-29",
        "calendars=1,abc",
        "calendars=" + ",".join(str(i) for i in range(1, 60)),
    ):
        r = client.get("/today.json?" + query)
        assert r.status_code == 400, query
        assert "error" in r.json()


def test_feb_29_only_in_leap_years(client):
    assert client.get("/today.json?date=2028-02-29").json()["date"] == "2028-02-29"


def test_day_pages_still_route(client):
    """/today.json must not be taken for a day key, and /today still renders."""
    assert client.get("/today").status_code == 200
    assert client.get("/today.json").headers["content-type"].startswith("application/json")
