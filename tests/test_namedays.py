"""The generated name day calendars load cleanly: every event is valid and kept apart."""

import json
from pathlib import Path

from celebratetoday import db, services

SPECS = sorted((Path(__file__).parent.parent / "seed/calendars").glob("namedays-*.json"))


def test_name_day_calendars_import_whole_and_idempotent(client):
    assert len(SPECS) >= 10
    with db.connect() as conn:
        for path in SPECS:
            spec = json.loads(path.read_text(encoding="utf8"))
            cc = path.stem.removeprefix("namedays-").upper()
            c, created, added = services.import_calendar_spec(conn, spec)
            # no day merged into another country's (or an existing) event
            assert created == added == len(spec["events"]), path.name
            assert {e["scope"] for e in services.calendar_events(conn, c["id"])} == {cc}
            assert services.import_calendar_spec(conn, spec)[1:] == (0, 0)
    r = client.get("/api/calendars/" + str(c["id"]) + "/export.json?year=2027")
    assert r.status_code == 200 and r.json()["days"]
