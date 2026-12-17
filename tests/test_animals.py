"""The Animals curated set: five animals a day, every one importable as-is."""

import json
from collections import Counter
from pathlib import Path

from celebratetoday import db, emoji, services

SPEC = Path(__file__).parent.parent / "seed" / "calendars" / "animals.json"


def test_animals_spec_shape():
    spec = json.loads(SPEC.read_text())
    events = spec["events"]
    assert len(events) == 5 * 365
    per_day = Counter((e["month"], e["day"]) for e in events)
    assert len(per_day) == 365 and set(per_day.values()) == {5}
    assert len({e["name"].lower() for e in events}) == len(events)
    for e in events:
        assert emoji.normalize(e["emoji"]) == e["emoji"], e["name"]
        assert 40 <= len(e["description"]) <= services.DESCRIPTION_MAX, e["name"]
        assert len(e["name"]) <= services.NAME_MAX
        assert set(e["tags"].split()) <= set(services.TAGS)


def test_animals_spec_imports(client):
    spec = json.loads(SPEC.read_text())
    with db.connect() as conn:
        c, created, added = services.import_calendar_spec(conn, spec)
        assert created == added == len(spec["events"])
        assert services.import_calendar_spec(conn, spec)[1:] == (0, 0)
    assert client.get("/calendar/animals").status_code == 200
