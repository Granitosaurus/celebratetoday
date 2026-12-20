"""Trusted translations from seed/translations/ (`ct translations import`)."""

import json
from pathlib import Path

from babel import Locale

from celebratetoday import db, services
from celebratetoday.config import LANGUAGES

SEED = Path(__file__).parent.parent / "seed"
HOLIDAYS = json.loads((SEED / "translations" / "holidays.json").read_text())


def load_holiday_calendars(conn):
    for r in json.loads((SEED / "events.json").read_text()):
        services.create_event(conn, None, r, source="seed", status="public")
    for f in sorted((SEED / "calendars").glob("holidays-*.json")):
        services.import_calendar_spec(conn, json.loads(f.read_text()))


def test_holiday_names_file_is_clean():
    keys = set()
    for r in HOLIDAYS:
        assert set(r) == {"name", "month", "day", "year", "field", "lang", "text", "origin"}
        # the file holds more languages than the site is offered in (config.LANGUAGES), so that
        # enabling one needs no regeneration; each must still be a real language code
        assert r["field"] == "name" and r["lang"] != "en"
        Locale.parse(r["lang"], sep="-")
        assert r["text"].strip() == r["text"] and r["text"] != r["name"]
        assert len(r["text"]) <= services.TRANSLATION_MAX["name"]
        assert r["origin"].startswith("python-holidays:")
        key = (r["name"], r["month"], r["day"], r["year"], r["lang"])
        assert key not in keys, key
        keys.add(key)


def test_holiday_names_import_onto_the_calendars(client):
    with db.connect() as conn:
        load_holiday_calendars(conn)
        res = services.import_translations(conn, HOLIDAYS)
        offered = [r for r in HOLIDAYS if r["lang"] in LANGUAGES]
        assert {r["lang"] for r in offered} == {"lt", "th"}
        assert not res["missing"], res["missing"][:3]
        assert len(res["saved"]) == len(offered)
        assert len(res["unsupported"]) == len(HOLIDAYS) - len(offered) > 0  # other languages
        again = services.import_translations(conn, HOLIDAYS)
        assert len(again["same"]) == len(offered) and not again["saved"]
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM translations WHERE lang NOT IN ('lt', 'th')"
            ).fetchone()["n"]
            == 0
        )
        xmas = services.find_duplicate(
            conn, {"name": "Christmas Day", "month": 12, "day": 25, "year": None},
            owner_id=None, status="public",
        )  # fmt: skip
        [shown] = services.translate_events(conn, [services.get_event(conn, xmas["id"])], "lt")
        assert shown["lang"] == "lt" and shown["name"] != "Christmas Day"
        row = conn.execute(
            "SELECT status, origin FROM translations WHERE event_id = ? AND lang = 'lt'",
            (xmas["id"],),
        ).fetchone()
        assert row["status"] == "approved" and row["origin"].startswith("python-holidays:")


def test_import_keeps_translations_approved_from_elsewhere(client):
    with db.connect() as conn:
        e = services.create_event(
            conn, None, {"name": "Christmas Day", "emoji": "🎄", "month": 12, "day": 25},
            status="public",
        )  # fmt: skip
        services.save_translation(
            conn, event_id=e["id"], field="name", lang="lt", text="Kalėdos", status="approved",
            origin="web",
        )  # fmt: skip
        rows = [
            {"name": "Christmas Day", "month": 12, "day": 25, "year": None, "field": "name",
             "lang": lang, "text": text, "origin": "python-holidays:0.111"}
            for lang, text in [("lt", "Šv. Kalėdos"), ("th", "วันคริสต์มาส"), ("lv", "Ziemassvētki")]
        ] + [{"name": "No Such Day", "month": 1, "day": 2, "year": None, "field": "name",
              "lang": "lt", "text": "Nėra", "origin": "python-holidays:0.111"}]  # fmt: skip
        res = services.import_translations(conn, rows)
        assert [r["lang"] for r in res["kept"]] == ["lt"]
        assert [r["lang"] for r in res["saved"]] == ["th"]
        assert [r["lang"] for r in res["unsupported"]] == ["lv"]
        assert [r["name"] for r in res["missing"]] == ["No Such Day"]
        [shown] = services.translate_events(conn, [services.get_event(conn, e["id"])], "lt")
        assert shown["name"] == "Kalėdos"
