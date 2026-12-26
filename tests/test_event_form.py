"""The event form: several countries, source links and dates, and what they do elsewhere."""

import sqlite3
from datetime import date

import pytest
from conftest import csrf, login_as, make_user

from celebratetoday import dates, db, feeds, services

BASE = {"name": "Fair", "emoji": "🎂", "month": "3", "day": "4", "visibility": "private"}


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: date(2027, 1, 1))


def save(client, path="/events/new", **fields):
    data = BASE | fields
    return client.post(
        path, data=data, headers={"x-csrftoken": csrf(client, path)}, follow_redirects=False
    )


def saved(name="Fair"):
    with db.read() as conn:
        e = conn.execute("SELECT * FROM events WHERE name = ?", (name,)).fetchone()
        return e and e | {"dates": [str(d) for d in services.event_dates(conn, e)]}


def test_several_of_each(client):
    login_as(client, make_user())
    r = save(client, scope=["WW", "LT", "", "LV"], repeat="dates",
             date=["2028-05-06", "", "2027-05-01", "2027-05-08"],
             url=["https://a.example/", "https://b.example/", "https://a.example/"])  # fmt: skip
    assert r.status_code in (302, 303), r.text
    e = saved()
    assert (e["scope"], e["also_in"]) == ("LT", "LV")
    assert e["dates"] == ["2027-05-01", "2027-05-08", "2028-05-06"]
    assert services.links_of(e) == ["https://a.example/", "https://b.example/"]
    page = client.get(services.event_url(e)).text
    assert "Lithuania, Latvia" in page and "on several dates" in page
    assert "a.example ↗" in page and "b.example ↗" in page and "May 8</a> 2027" in page
    for day, there in (("05-01", True), ("05-08", True), ("05-06", False), ("03-04", False)):
        assert ("Fair" in client.get(f"/{day}").text) is there
    for cc, there in (("LT", True), ("LV", True), ("PL", False)):
        with db.read() as conn:
            _, n = services.list_events(conn, {"id": e["owner_id"]}, scope=cc, year=2028)
        assert n == there


def test_edit_shows_and_changes_them(client):
    login_as(client, make_user())
    save(client, scope=["LT", "LV"], repeat="dates", date=["2027-05-01", "2028-05-06"],
         url=["https://a.example/", "https://b.example/"])  # fmt: skip
    path = services.event_url(saved()) + "/edit"
    form = client.get(path).text
    assert 'value="2027-05-01"' in form and 'value="2028-05-06"' in form
    assert 'value="LV" selected' in form and 'value="https://b.example/"' in form
    save(client, path, scope="PL", repeat="dates", date="2029-07-07", url="")
    e = saved()
    assert (e["scope"], e["also_in"], e["url"], e["links"]) == ("PL", "", "", "")
    assert (e["moves"], e["year"], e["dates"]) == (0, 2029, ["2029-07-07"])
    save(client, path, scope="PL", repeat="yearly")
    e = saved()
    assert (e["moves"], e["year"], e["month"], e["day"], e["dates"]) == (0, None, 3, 4, [])


def test_a_day_of_another_year_is_still_among_ones_own(client):
    login_as(client, make_user())
    save(client, repeat="dates", date=["2029-05-01", "2030-05-06"])
    save(client, name="Once", repeat="dates", date="2029-05-01")
    page = client.get("/events?tab=mine").text
    assert "Fair" in page and "Once" in page


@pytest.mark.parametrize(
    ("fields", "says"),
    [
        ({"repeat": "dates", "date": ["", ""]}, "Pick a date."),
        ({"repeat": "dates", "date": "2027-02-30"}, "real day"),
        ({"repeat": "dates", "date": "1999-02-03"}, "between 2000 and 2100"),
        ({"scope": ["LT", "ZZ"]}, "Pick a country"),
        ({"url": [f"https://a.example/{n}" for n in range(9)]}, "at most 8 source links"),
        ({"url": ["https://ok.example/", "http://no.example/"]}, "https://"),
    ],
)
def test_bad_input_keeps_what_was_typed(client, fields, says):
    login_as(client, make_user())
    r = save(client, **fields)
    assert r.status_code == 400 and says in r.text and 'value="Fair"' in r.text
    assert saved() is None
    if isinstance(fields.get("url"), list):
        assert all(f'value="{u}"' in r.text for u in fields["url"])


def test_any_shared_date_is_a_duplicate(client):
    login_as(client, make_user())
    save(client, repeat="dates", date=["2027-05-01", "2028-05-06"])
    r = save(client, repeat="dates", date=["2028-05-06", "2029-05-09"])
    assert r.status_code == 400 and "already exists" in r.text
    assert save(client, repeat="dates", date="2029-05-09").status_code in (302, 303)


def test_a_library_day_that_moves_keeps_its_dates(client):
    login_as(client, make_user(admin=True))
    with db.connect() as conn:
        e = services.create_event(conn, None, BASE | {"scope": "WW"}, status="public")
        services.set_event_dates(conn, e["id"], [date(2027, 3, 4), date(2028, 3, 3)])
    path = services.event_url(e) + "/edit"
    assert 'name="repeat"' not in client.get(path).text
    save(client, path, repeat="yearly", description="New")
    e = saved()
    assert e["description"] == "New" and e["dates"] == ["2027-03-04", "2028-03-03"]


def test_each_countrys_calendar_gets_it(client):
    with db.connect() as conn:
        row = {**BASE, "scope": "LT LV", "tags": "culture"}
        e = services.create_event(conn, None, row, source="seed", status="public")
        services.fill_site_calendars(conn)
        homes = {c["country"] for c in services.event_home_calendars(conn, e["id"])}
    assert homes == {"LT", "LV"}


def test_two_dates_in_a_year_are_two_entries_in_the_feed(client):
    user = make_user()
    with db.connect() as conn:
        data = BASE | {"repeat": "dates", "date": ["2027-05-01", "2027-05-08"]}
        e = services.create_event(conn, user, data)
        c = services.create_calendar(conn, user, "Mine", "", "🎲", "private")
        services.add_calendar_events(conn, user, c["id"], [e["id"]])
        ics = feeds.ics(c, services.calendar_events(conn, c["id"], (2027,)))
    uids = [line for line in ics.splitlines() if line.startswith("UID")]
    assert len(uids) == len(set(uids)) == 2


def test_an_older_database_gets_the_new_shape(tmp_path):
    path = tmp_path / "old.sqlite3"
    db.init_db(path)
    with sqlite3.connect(path) as conn:  # back to v12
        conn.executescript(
            """DROP VIEW occurrences; DROP TABLE event_dates;
               ALTER TABLE events DROP COLUMN also_in; ALTER TABLE events DROP COLUMN links;
               CREATE TABLE event_dates (event_id INTEGER NOT NULL REFERENCES events(id)
                 ON DELETE CASCADE, year INTEGER NOT NULL, month INTEGER NOT NULL,
                 day INTEGER NOT NULL, PRIMARY KEY (event_id, year)) WITHOUT ROWID;
               INSERT INTO events (id, slug, name, month, day, moves, created_at, updated_at)
                 VALUES (1, 'x', 'X', 1, 2, 1, '', '');
               INSERT INTO event_dates VALUES (1, 2027, 1, 2);
               PRAGMA user_version = 12;"""
        )
    db.init_db(path)
    with db.connect(path) as conn:
        conn.execute("INSERT INTO event_dates VALUES (1, 2027, 1, 9)")
        rows = conn.execute("SELECT day, also_in, links FROM occurrences ORDER BY day").fetchall()
    assert rows == [{"day": d, "also_in": "", "links": ""} for d in (2, 9)]
