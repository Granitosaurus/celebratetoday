"""The curated Cities calendar (seed/calendars/cities.json): three cities a day, all year."""

import json
from collections import Counter
from pathlib import Path

from celebratetoday import dates, db, emoji, services

SPEC = json.loads((Path(__file__).parent.parent / "seed" / "calendars" / "cities.json").read_text())
EVENTS = SPEC["events"]


def test_three_cities_every_day_but_leap_day():
    per_day = Counter((e["month"], e["day"]) for e in EVENTS)
    assert (2, 29) not in per_day  # a leap-day trio would show up once every four years
    assert len(per_day) == 365
    assert set(per_day.values()) == {3}


def test_each_day_mixes_countries_and_emoji():
    days: dict[tuple[int, int], list[dict]] = {}
    for e in EVENTS:
        days.setdefault((e["month"], e["day"]), []).append(e)
    for key, trio in days.items():
        assert len({e["scope"] for e in trio}) == 3, key
        assert len({e["emoji"] for e in trio}) == 3, key  # the watch shows a day's emoji together


def test_fields_pass_the_event_rules():
    seen = set()
    for e in EVENTS:
        assert dates.is_valid(e["month"], e["day"])
        assert e["scope"] in services.COUNTRIES and e["scope"] != services.WORLDWIDE
        assert emoji.normalize(e["emoji"]) == e["emoji"]
        assert 0 < len(e["name"]) <= services.NAME_MAX
        assert 0 < len(e["description"]) <= services.DESCRIPTION_MAX
        assert services.clean_tags(e["tags"]) == e["tags"]
        key = (e["name"], e["scope"])
        assert key not in seen, key
        seen.add(key)


def test_imports_as_a_listed_calendar(client):
    with db.connect() as conn:
        c, created, added = services.import_calendar_spec(conn, SPEC)
        assert (created, added) == (len(EVENTS), len(EVENTS))
        assert c["listing"] == "listed"
        again = services.import_calendar_spec(conn, SPEC)
    assert again[1:] == (0, 0)  # idempotent
