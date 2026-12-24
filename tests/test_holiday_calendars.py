"""The public holiday sets in seed/calendars/holidays-*.json (scripts/public_holidays.py)."""

import json
from pathlib import Path

SEED = Path(__file__).parent.parent / "seed"
FILES = sorted((SEED / "calendars").glob("holidays-*.json"))


def test_holiday_calendars_import_once_and_share_events(client):
    from celebratetoday import db, services

    assert len(FILES) == 13
    with db.connect() as conn:
        for r in json.loads((SEED / "events.json").read_text()):
            services.create_event(conn, None, r, source="seed", status="public")
        before = conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"]
        cals = {}
        for f in FILES:
            spec = json.loads(f.read_text())
            c, _created, added = services.import_calendar_spec(conn, spec)
            assert added == len(spec["events"]), f.name  # every row valid, none dropped
            cals[f.stem] = c
        # shared holidays are one event, and the library's own are reused
        for name, month, day, year in [
            ("Christmas Day", 12, 25, None),
            ("New Year's Day", 1, 1, None),
            ("Easter", 3, 28, 2027),
            ("May Day", 5, 1, None),
            ("Vukovar Massacre Memorial Day", 11, 18, None),
        ]:
            n = conn.execute(
                "SELECT COUNT(*) AS n FROM events WHERE name = ? AND month = ? AND day = ?"
                " AND year IS ?",
                (name, month, day, year),
            ).fetchone()["n"]
            assert n == 1, name
        assert conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"] > before
        # re-importing changes nothing
        for f in FILES:
            assert services.import_calendar_spec(conn, json.loads(f.read_text()))[1:] == (0, 0)
        # the sets stay out of Official
        official = services.create_calendar(conn, None, "International", "", "🎉", "listed")
        services.fill_site_calendars(conn)
        names = {e["name"] for e in services.calendar_events(conn, official["id"])}
        assert "Lithuanian Statehood Day" not in names

    lt = cals["holidays-lt"]
    days = client.get(f"/api/calendars/{lt['id']}/export.json?year=2027&full=1").json()["days"]
    assert [e["n"] for e in days["07-06"]] == ["Lithuanian Statehood Day"]
    assert {"n": "Easter", "y": 2027} in [{"n": e["n"], "y": e.get("y")} for e in days["03-28"]]
    # the export carries next year's Easter too, marked with its year
    assert [e.get("y") for e in days["04-16"] if e["n"] == "Easter"] == [2028]


def test_australia_lists_state_holidays_beside_its_library_days(client):
    from celebratetoday import db, services

    spec = json.loads((SEED / "calendars" / "holidays-au.json").read_text())
    on = {(e["name"], e["year"]): (e["month"], e["day"]) for e in spec["events"]}
    assert on["King's Birthday", 2027] == (6, 14)
    assert on["Melbourne Cup Day", 2028] == (11, 7)
    assert on["Reconciliation Day", 2027] == (5, 31)
    assert not any(" in ." in e["description"] for e in spec["events"])  # no native name
    with db.connect() as conn:
        for r in json.loads((SEED / "events.json").read_text()):
            if r["scope"] == "AU" or r["name"] == "Boxing Day":
                services.create_event(conn, None, r, source="seed", status="public")
        c, _created, _added = services.import_calendar_spec(conn, spec)
        events = {e["name"]: e for e in services.calendar_events(conn, c["id"])}
        # Anzac Day is military, so it is only here because it is a public holiday
        assert "holiday" in events["Anzac Day"]["tags"].split()
        assert "Fairy Bread Day" in events and "Boxing Day" in events
        assert "National Flag Day" not in events
