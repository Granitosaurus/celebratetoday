"""Event drawings: which event shows one, and that the published set is sound."""

import json
import re
from pathlib import Path

import pytest

from celebratetoday import art, db, emoji, services

ROOT = Path(__file__).resolve().parent.parent
CANARY = {"name": "Atlantic canary", "slug": "atlantic-canary", "emoji": "🐦", "month": 1, "day": 5}


@pytest.fixture
def drawn(tmp_path, monkeypatch):
    for kind in ("press", "flat"):
        (tmp_path / kind / "animals").mkdir(parents=True)
        (tmp_path / kind / "animals" / "atlantic-canary.webp").write_bytes(b"")
    manifest = tmp_path / "event_art.json"
    manifest.write_text(json.dumps({"01-05/atlantic-canary": ["animals/atlantic-canary", "🐦"]}))
    monkeypatch.setattr(art, "PRINTED_DIR", tmp_path)
    monkeypatch.setattr(art, "MANIFEST", manifest)
    art._manifest.cache_clear()
    art._printed.cache_clear()
    yield tmp_path
    art._manifest.cache_clear()
    art._printed.cache_clear()


def test_event_shows_its_drawing(drawn):
    html = str(art.img(CANARY, "press", alt="Atlantic canary, its key emoji"))
    assert 'src="/static/art/press/animals/atlantic-canary.webp?v=' in html
    assert 'alt="Atlantic canary"' in html and 'class="emoji-press ' in html
    assert 'alt=""' in str(art.img(CANARY, "flat"))


def test_name_is_escaped(drawn):
    assert "<b>" not in str(art.img({**CANARY, "name": '"><b>'}, alt="x"))


def test_a_numbered_slug_is_the_same_event(drawn):
    assert art.find({**CANARY, "slug": "atlantic-canary-2"}) == "animals/atlantic-canary"


@pytest.mark.parametrize(
    "change",
    [
        {"shown_emoji": "🐤"},  # the calendar's own pick
        {"emoji": "🐤"},  # the event's emoji was changed since
        {"day": 6},
        {"slug": "canary"},
        {"owner_id": 7},  # a user's event that happens to have the name
    ],
)
def test_otherwise_the_emoji_stays(drawn, change):
    assert art.find({**CANARY, **change}) is None
    assert "/static/art/" not in str(art.img({**CANARY, **change}))


def test_unprinted_drawing_falls_back(drawn):
    (drawn / "press" / "animals" / "atlantic-canary.webp").unlink()
    art._printed.cache_clear()
    assert art.find(CANARY, "press") is None
    assert art.find(CANARY, "flat")


def test_pages_show_it_and_the_watch_does_not(client, drawn):
    spec = {
        "title": "Animals",
        "events": [{k: v for k, v in CANARY.items() if k != "slug"} | {"description": "Sings."}],
    }
    with db.connect() as conn:
        c, _, _ = services.import_calendar_spec(conn, spec)
    for page in ("/01-05", "/e/atlantic-canary", "/calendar/animals"):
        response = client.get(page)
        assert response.status_code == 200, page
        assert "/static/art/" in response.text, page
    export = client.get(f"/api/calendars/{c['id']}/export.json").text
    assert "🐦" in export or "\\ud83d\\udc26" in export
    assert "/static/art/" not in export


# ---------------------------------------------------------------- the published set

SVGS = sorted((ROOT / "seed" / "art").glob("*/*.svg"))
MANIFEST = json.loads((ROOT / "celebratetoday" / "event_art.json").read_text())


def test_every_drawing_is_used_and_exists():
    names = {f"{p.parent.name}/{p.stem}" for p in SVGS}
    assert names and names == {name for name, _ in MANIFEST.values()}


def test_entries_are_well_formed():
    for key, (name, mark) in MANIFEST.items():
        assert re.fullmatch(r"\d\d-\d\d/[a-z0-9-]+", key), key
        assert re.fullmatch(r"[a-z0-9-]+/[a-z0-9-]+", name), name
        assert emoji.normalize(mark) == mark, key


def test_drawings_hold_nothing_active():
    for p in SVGS:
        svg = p.read_text()
        assert not re.search(r"<(script|style|image|foreignObject|a|!)\b|\son\w+=", svg), p
        assert all(ref.startswith("#") for ref in re.findall(r'href="([^"]*)"', svg)), p
