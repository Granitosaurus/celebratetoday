"""The Flowers, Dishes and Minerals sets: valid entries for every day, importable as they are."""

import json
import sys
from collections import Counter
from pathlib import Path

import pytest

from celebratetoday import dates, db, services

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import daily_sets  # noqa: E402

CALENDARS = ROOT / "seed" / "calendars"


def load(key):
    return json.loads((CALENDARS / f"{key}.json").read_text())


@pytest.fixture(params=daily_sets.SETS)
def key(request):
    return request.param


def test_valid_entries_for_every_day(key):
    events, conf = load(key)["events"], daily_sets.SETS[key]
    count = Counter((e["month"], e["day"]) for e in events)
    every_day = {(m, d) for m in range(1, 13) for d in range(1, 32) if dates.is_valid(m, d)}
    assert set(count) == every_day and set(count.values()) == {conf["per_day"]}
    assert len({e["name"].lower() for e in events}) == len(events)
    for e in events:
        f = services._fields(e)  # raises on a bad emoji, date, tag or url
        assert f["description"] == e["description"] and f["tags"] == conf["tags"], e["name"]
        assert f["emoji"] == e["emoji"], e["name"]
        assert f["url"].startswith("https://en.wikipedia.org/wiki/"), e["name"]


def test_file_is_what_the_script_makes(key):
    lines = (ROOT / "seed" / f"{key}.jsonl").read_text().splitlines()
    assert {r["name"] for r in map(json.loads, lines) if r["pick"]} == {
        e["name"] for e in load(key)["events"]
    }


def test_nothing_doubles_another_calendar_that_day(key):
    busy = daily_sets.taken(key)
    for e in load(key)["events"]:
        assert (daily_sets.words(e["name"]), e["month"], e["day"]) not in busy, e["name"]


def test_pinned_entries_are_on_their_day(key):
    busy = daily_sets.taken(key)
    day = {e["name"]: (e["month"], e["day"]) for e in load(key)["events"]}
    for name, pinned in daily_sets.PINNED[key].items():
        assert day[name] == pinned or (daily_sets.words(name), *pinned) in busy, name


def test_imports_as_a_listed_set(client, key):
    spec = load(key)
    with db.connect() as conn:
        c, created, added = services.import_calendar_spec(conn, spec)
        assert created == added == len(spec["events"]) and c["listing"] == "listed"
        assert services.import_calendar_spec(conn, spec)[1:] == (0, 0)
    assert client.get(f"/calendar/{key}").status_code == 200
