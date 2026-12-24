"""`ct load-seeds`, which every deploy runs."""

import json

from celebratetoday import cli, db, services, translate


def test_load_seeds_imports_only_what_changed(client, tmp_path, monkeypatch, capsys):
    seed = tmp_path / "seed"
    (seed / "calendars").mkdir(parents=True)
    (seed / "translations" / "machine").mkdir(parents=True)
    monkeypatch.setattr(translate, "SEED_DIR", seed / "translations" / "machine")
    event = {"name": "Fig Day", "emoji": "🍇", "month": 5, "day": 2, "year": None}
    spec = {"title": "Figs", "blurb": "All about figs.", "emoji": "🍇", "events": [event]}
    file = seed / "calendars" / "figs.json"
    file.write_text(json.dumps(spec))
    (seed / "calendars" / "NOTES.md").write_text("not a spec")
    name = {"name": "Fig Day", "month": 5, "day": 2, "year": None, "field": "name"}
    row = name | {"lang": "lt", "text": "Figų diena", "origin": "web"}
    (seed / "translations" / "names.json").write_text(json.dumps([row]))

    cli.load_seeds(seed)
    out = capsys.readouterr().out
    assert "Figs: 1 new events" in out and "1 saved" in out
    cli.load_seeds(seed)
    out = capsys.readouterr().out
    assert "Figs" not in out and "1 unchanged" in out
    cli.load_seeds(seed, force=True)
    assert "Figs: 0 new events" in capsys.readouterr().out

    spec["events"].append(event | {"name": "Date Day", "day": 3})
    file.write_text(json.dumps(spec))
    cli.load_seeds(seed)
    assert "Figs: 1 new events" in capsys.readouterr().out
    with db.connect() as conn:
        c = services.get_calendar_by_path(conn, None, "figs")
        assert len(services.calendar_events(conn, c["id"])) == 2
