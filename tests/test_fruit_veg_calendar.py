"""The Fruit set: one valid entry for every day, importable as is."""

import json
from pathlib import Path

from celebratetoday import dates, db, services

SPEC = Path(__file__).parent.parent / "seed" / "calendars" / "fruit-and-vegetables.json"


def test_one_valid_entry_per_day():
    spec = json.loads(SPEC.read_text())
    events = spec["events"]
    days = {(e["month"], e["day"]) for e in events}
    every_day = {(m, d) for m in range(1, 13) for d in range(1, 32) if dates.is_valid(m, d)}
    assert days == every_day and len(events) == len(every_day)
    assert len({e["name"].lower() for e in events}) == len(events)
    for e in events:
        f = services._fields(e)  # raises on a bad emoji, date, tag or url
        assert f["description"] == e["description"] and f["tags"] == "food plants"
        assert f["url"].startswith("https://en.wikipedia.org/wiki/")


def test_imports_as_a_listed_set(client):
    spec = json.loads(SPEC.read_text())
    with db.connect() as conn:
        c, created, added = services.import_calendar_spec(conn, spec)
        assert created == added == len(spec["events"]) and c["listing"] == "listed"
        assert services.import_calendar_spec(conn, spec)[1:] == (0, 0)
    assert client.get("/calendar/fruit").status_code == 200


def test_replaces_the_old_calendar(client):
    """The calendar was called Fruit and Vegetable of the Day: its address still leads here."""
    spec = json.loads(SPEC.read_text())
    with db.connect() as conn:
        old = {"title": "Fruit and Vegetable of the Day", "events": spec["events"][:3]}
        before = services.import_calendar_spec(conn, old)[0]
        after = services.import_calendar_spec(conn, spec)[0]
        assert after["id"] == before["id"] and after["slug"] == "fruit"
    page = client.get("/calendar/fruit-and-vegetable-of-the-day", follow_redirects=False)
    assert page.status_code == 301


def test_no_shared_events_with_other_sets():
    """A name on the same date as another set's event would be merged into one event."""
    ours = {
        (e["name"].lower(), e["month"], e["day"]) for e in json.loads(SPEC.read_text())["events"]
    }
    for other in SPEC.parent.glob("*.json"):
        if other != SPEC:
            for e in json.loads(other.read_text())["events"]:
                assert (e["name"].lower(), e["month"], e["day"]) not in ours, (
                    other.name,
                    e["name"],
                )
