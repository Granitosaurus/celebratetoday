"""`draw_events.py --backfill`: which events it takes next. Needs the `press` group (numpy)."""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("numpy")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import draw_events  # noqa: E402

TODAY = date(2026, 12, 23)


@pytest.fixture
def folders(tmp_path, monkeypatch):
    monkeypatch.setattr(draw_events, "OUT", tmp_path / "work")
    monkeypatch.setattr(draw_events, "PUBLISHED", tmp_path / "art")
    monkeypatch.setattr(draw_events, "DRAWN", ("animals",))
    rows = [
        {"name": name, "month": month, "day": day}
        for name, month, day in [
            ("Yesterday", 12, 22), ("New year", 1, 1), ("Today", 12, 23), ("Summer", 7, 1),
            ("Drawn", 12, 24), ("Rejected", 12, 24), ("Fits", 12, 24), ("Published", 12, 24),
        ]
    ]  # fmt: skip
    monkeypatch.setattr(draw_events, "seed_rows", lambda calendar: rows)
    work, art = tmp_path / "work" / "animals", tmp_path / "art" / "animals"
    work.mkdir(parents=True)
    art.mkdir(parents=True)
    (work / "drawn.json").write_text(json.dumps({"status": "approved"}))
    (work / "rejected.json").write_text(json.dumps({"status": "rejected"}))
    (work / "fits.spec.json").write_text(json.dumps({"spec": {"emoji_fits": True}}))
    (work / "summer.spec.json").write_text(json.dumps({"spec": {"emoji_fits": False}}))
    (art / "published.svg").write_text("<svg/>")


def test_backfill_skips_the_done_and_takes_half_done_then_soonest(folders):
    names = [e["name"] for e in draw_events.backfill(["animals"], TODAY)]
    assert names == ["Summer", "Today", "New year", "Yesterday"]


def test_dry_run_draws_nothing(folders, monkeypatch, capsys):
    fixed = type("fixed", (date,), {"today": classmethod(lambda cls: TODAY)})
    monkeypatch.setattr(draw_events, "date", fixed)
    monkeypatch.setattr(draw_events, "make", lambda *a: pytest.fail("it drew"))
    monkeypatch.setattr(sys, "argv", ["draw_events.py", "--backfill", "--dry-run", "--limit", "2"])
    assert draw_events.main() == 0
    out = capsys.readouterr().out
    assert "4 events still to draw, taking 2" in out
    assert "animals/today" in out and "new-year" not in out


def test_backfill_takes_a_calendar_with_nothing_drawn_yet(folders, monkeypatch, capsys):
    monkeypatch.setattr(draw_events, "DRAWN", ("animals", "dishes"))
    monkeypatch.setattr(sys, "argv", ["draw_events.py", "--backfill", "--dry-run", "--limit", "99"])
    assert draw_events.main() == 0
    assert "dishes/today" in capsys.readouterr().out
