"""The generated name day calendars load cleanly: one valid event per name, each calendar
whole, and a name two countries share on a date stored once."""

import json
from pathlib import Path

from celebratetoday import db, services

SPECS = sorted((Path(__file__).parent.parent / "seed/calendars").glob("namedays-*.json"))


def key(e: dict) -> tuple:
    return (e["name"].lower(), e["month"], e["day"], e.get("year"))


def test_name_day_calendars_import_whole_and_idempotent(client):
    assert len(SPECS) >= 10
    specs = {p: json.loads(p.read_text(encoding="utf8")) for p in SPECS}
    unique = {key(e) for s in specs.values() for e in s["events"]}
    total = 0
    with db.connect() as conn:
        for path, spec in specs.items():
            cc = path.stem.removeprefix("namedays-").upper()
            assert len({key(e) for e in spec["events"]}) == len(spec["events"]), path.name
            # names this country shares with another name that country in the description
            assert all(
                e["scope"] == cc or cc_name(cc) in e["description"] for e in spec["events"]
            ), path.name
            c, created, added = services.import_calendar_spec(conn, spec)
            assert added == len(spec["events"]), path.name
            total += created
            assert services.import_calendar_spec(conn, spec)[1:] == (0, 0)
            assert len(services.calendar_events(conn, c["id"])) == len(spec["events"])
    assert total == len(unique)
    r = client.get("/api/calendars/" + str(c["id"]) + "/export.json?year=2027")
    assert r.status_code == 200 and r.json()["days"]


def cc_name(cc: str) -> str:
    return json.loads(
        (Path(__file__).parent.parent / "seed/calendars" / f"namedays-{cc.lower()}.json").read_text(
            encoding="utf8"
        )
    )["title"].removeprefix("Name Days: ")


def test_import_syncs_changes_and_removals(client):
    """Re-importing a changed spec updates set events and drops the ones that left it."""
    spec = {
        "title": "Sync Test",
        "emoji": "📛",
        "events": [
            {"name": "Alpha", "emoji": "📛", "month": 3, "day": 4, "description": "old"},
            {"name": "Beta", "emoji": "📛", "month": 3, "day": 4},
        ],
    }
    with db.connect() as conn:
        c, created, _ = services.import_calendar_spec(conn, spec)
        assert created == 2
        spec["events"] = [
            {"name": "Alpha", "emoji": "", "month": 3, "day": 4, "description": "new"}
        ]
        spec["emoji"] = ""
        c, created, _ = services.import_calendar_spec(conn, spec)
        assert created == 0
        rows = services.calendar_events(conn, c["id"])
        assert [(r["name"], r["emoji"], r["description"]) for r in rows] == [("Alpha", "", "new")]
        assert c["emoji"] == ""
        assert not conn.execute("SELECT 1 FROM events WHERE name = 'Beta'").fetchone()
