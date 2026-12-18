import json
from pathlib import Path

from celebratetoday import db, emoji, services

SPEC = Path(__file__).resolve().parents[1] / "seed" / "calendars" / "emoji-of-the-day.json"


def test_emoji_of_the_day_spec_is_drawable_and_covers_every_day():
    spec = json.loads(SPEC.read_text())
    events = spec["events"]
    chars = [e["emoji"] for e in events]
    assert len(chars) == len(set(chars)), "each emoji appears once"
    assert all(emoji.normalize(c) == c for c in chars), "stored as the watch draws it"
    per_day: dict[tuple[int, int], int] = {}
    for e in events:
        per_day[e["month"], e["day"]] = per_day.get((e["month"], e["day"]), 0) + 1
        assert set(e["tags"].split()) <= set(services.TAGS)
        assert len(e["description"]) <= services.DESCRIPTION_MAX
    assert len(per_day) == 366 and set(per_day.values()) <= {3, 4}
    assert any(e["emoji"] == "📅" and (e["month"], e["day"]) == (7, 17) for e in events)


def test_emoji_of_the_day_imports(client):
    spec = json.loads(SPEC.read_text())
    with db.connect() as conn:
        c, created, added = services.import_calendar_spec(conn, spec)
        assert created == added == len(spec["events"])
        assert services.import_calendar_spec(conn, spec)[1:] == (0, 0)
    assert client.get(f"/calendar/{c['slug']}").status_code == 200
    body = client.get(f"/api/calendars/{c['id']}/export.json").json()
    assert sum(len(v) for v in body["days"].values()) in (1355, 1358)  # Feb 29: leap years
