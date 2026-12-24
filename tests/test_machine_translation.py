"""Batch machine translation (`translate.py`, `ct translate ...`): what needs doing, the seed
translation memory, the checks on a backend's answers, and that human rows always win."""

import json

import pytest

from celebratetoday import cli, db, services, translate


@pytest.fixture
def seed_dir(tmp_path, monkeypatch):
    root = tmp_path / "translations"
    monkeypatch.setattr(translate, "SEED_DIR", root)
    return root


def make_set(slug_title, events, blurb="A set."):
    with db.connect() as conn:
        c, _, _ = services.import_calendar_spec(
            conn, {"title": slug_title, "blurb": blurb, "emoji": "", "events": events}
        )
        return c


def ev(name, desc, day=1):
    return {"name": name, "emoji": "🎉", "month": 1, "day": day, "description": desc}


def jobs(langs=("lt",), **kw):
    with db.read() as conn:
        return translate.find_jobs(conn, langs, **kw)


def keyset(js):
    return {(j.kind, j.field, j.lang, j.text) for j in js}


def test_tier_langs():
    assert translate.tier_langs("tier1") == ["lt", "th"]
    assert translate.tier_langs("tier2") == []
    assert translate.tier_langs("lt,th,lt") == ["lt", "th"]
    with pytest.raises(ValueError):
        translate.tier_langs("en")


def test_names_from_elsewhere_and_name_days(client):
    make_set("Cities", [ev("Vilnius", "Capital of Lithuania.")])
    make_set("Name Days: Lithuania", [ev("Jonas", "Lithuanian name day.")])
    make_set("Moon 2027", [ev("Full Moon", "The Moon is full.")])
    got = keyset(jobs())
    assert ("event", "description", "lt", "Capital of Lithuania.") in got
    assert ("event", "description", "lt", "Lithuanian name day.") in got
    assert ("event", "name", "lt", "Full Moon") in got
    assert ("calendar", "title", "lt", "Cities") in got
    assert ("event", "name", "lt", "Vilnius") not in got  # Wikidata fills it
    assert ("event", "name", "lt", "Jonas") not in got
    filled = keyset(jobs(fill_names=True))
    assert ("event", "name", "lt", "Vilnius") in filled
    assert ("event", "name", "lt", "Jonas") not in filled  # a name day stays a name


def test_decks_filter_and_user_content_left_out(client):
    make_set("Cities", [ev("Vilnius", "Capital of Lithuania.")])
    make_set("Moon 2027", [ev("Full Moon", "The Moon is full.")])
    only = keyset(jobs(decks=["moon-2027"]))
    assert ("event", "description", "lt", "The Moon is full.") in only
    assert not any(t[3] == "Capital of Lithuania." for t in only)
    from conftest import make_user

    user = make_user()
    with db.connect() as conn:
        services.create_event(conn, user, ev("My Day", "Mine.", day=2), status="public")
        services.create_calendar(conn, user, "Mine", "My own.", "", "listed")
    texts = {t[3] for t in keyset(jobs())}
    assert "Mine." not in texts and "My own." not in texts


def test_approved_wins_and_stale_machine_is_redone(client):
    c = make_set("Moon 2027", [ev("Full Moon", "The Moon is full.")])
    with db.read() as conn:
        e = services.calendar_events(conn, c["id"])[0]
    with db.connect() as conn:
        services.save_translation(
            conn, event_id=e["id"], field="name", lang="lt", text="Pilnatis", status="approved"
        )
        services.save_translation(
            conn, event_id=e["id"], field="description", lang="lt", text="Mėnulis pilnas.",
            status="machine",
        )  # fmt: skip
        services.save_translation(
            conn, event_id=e["id"], field="description", lang="th", text="x", status="proposed"
        )
    got = keyset(jobs(("lt", "th")))
    assert not any(t[1] == "name" and t[2] == "lt" for t in got)
    assert not any(t[1] == "description" and t[2] == "lt" for t in got)
    assert ("event", "description", "th", "The Moon is full.") in got  # a proposal hides nothing
    with db.connect() as conn:
        conn.execute("UPDATE events SET description = 'Full again.' WHERE id = ?", (e["id"],))
    assert ("event", "description", "lt", "Full again.") in keyset(jobs())


def test_memory_round_trip_dedupes_by_source(client, seed_dir):
    make_set(
        "Name Days: Latvia", [ev("Anna", "Latvian name day."), ev("Ilze", "Latvian name day.")]
    )
    js = jobs()
    items = translate.pending_items(js)["lt"]
    assert [i.text for i in items].count("Latvian name day.") == 1
    m = translate.Memory.load()
    for it in items:
        m.put("lt", it.text, f"LT {it.text}", "machine:test")
    m.put("lt", "Name Days: Latvia", "Latvijos vardadieniai", "web")
    m.save()
    body = json.loads((seed_dir / "lt.json").read_text())
    assert body["origin"] == "machine:test"
    assert list(body["origins"].values()) == ["web"]
    assert (
        services.source_hash("Latvian name day.")
        in json.loads((seed_dir / "en.json").read_text())["strings"]
    )
    m2 = translate.Memory.load()
    with db.connect() as conn:
        left = translate.apply_memory(conn, js, m2)
        rows = conn.execute(
            "SELECT text, origin FROM translations"
            " WHERE status = 'machine' AND field = 'description'"
        ).fetchall()
    assert len(rows) == 2 and {r["text"] for r in rows} == {"LT Latvian name day."}
    assert left == [j for j in js if m2.get("lt", j.text) is None]
    title = [j for j in js if j.field == "title"][0]
    assert m2.origin("lt", title.text) == "web"
    assert jobs() == left  # done rows don't come back


def test_load_rewrites_corrected_machine_rows_only(client, seed_dir):
    make_set("Cheese", [ev("Brie", "Soft cheese."), ev("Feta", "Brined cheese.", day=2)])
    m = translate.Memory.load()
    for it in translate.pending_items(jobs())["lt"]:
        m.put("lt", it.text, f"LT {it.text}", "machine:test")
    m.save()
    with db.connect() as conn:
        translate.apply_memory(conn, jobs(), translate.Memory.load())
        feta = conn.execute("SELECT id FROM events WHERE name = 'Feta'").fetchone()["id"]
        services.save_translation(
            conn, field="description", lang="lt", text="Sūrymo sūris.", status="approved",
            event_id=feta,
        )  # fmt: skip
    m = translate.Memory.load()
    m.put("lt", "Soft cheese.", "Minkštas sūris.", "machine:review")
    m.put("lt", "Brined cheese.", "Sūrus sūris.", "machine:review")
    m.save()
    with db.connect() as conn:
        # the machine row under Feta's approved one is refreshed too; it stays hidden
        assert translate.refresh_machine(conn, translate.Memory.load(), ["lt"]) == 2
        rows = {
            (r["text"], r["status"])
            for r in conn.execute(
                "SELECT text, status FROM translations WHERE field = 'description'"
            )
        }
        assert translate.refresh_machine(conn, translate.Memory.load(), ["lt"]) == 0
    assert ("Minkštas sūris.", "machine") in rows
    assert ("Sūrymo sūris.", "approved") in rows


@pytest.mark.parametrize(
    "src,out,ok",
    [
        ("Added in Unicode 6.0 (2010). U+1F386.", "Pridėta 2010 m. U+1F386.", True),
        ("Added in 2010. U+1F386.", "Pridėta.", False),  # lost the code and the year
        ("Short.", "", False),
        ("Short.", "x" * 60, False),  # far longer than the source
        ("Pizza Day", "  Picos   diena ", True),
    ],
)
def test_check(src, out, ok):
    it = translate.Item(services.source_hash(src), src, "description", "deck")
    assert (translate.check(it, out) is not None) is ok


def test_batches_keep_decks_apart():
    items = [
        translate.Item(str(i), "t" * 100, "description", "a" if i < 5 else "b") for i in range(9)
    ]
    bs = translate.batches(items, max_items=3)
    assert [len(b) for b in bs] == [3, 2, 3, 1]
    assert all(len({i.deck for i in b}) == 1 for b in bs)


def fill(out_dir, make):
    """Fill the `text` of every row of every chunk in `out_dir` with make(row)."""
    for p in sorted(out_dir.glob("*.jsonl")):
        rows = [json.loads(line) for line in p.read_text().splitlines()]
        p.write_text(
            "\n".join(json.dumps({**r, "text": make(r)}, ensure_ascii=False) for r in rows)
        )


def test_fields_filter(client, seed_dir):
    make_set("Moon 2027", [ev("Full Moon", "The Moon is full.")])
    assert {j.field for j in jobs()} == {"title", "blurb", "name", "description"}
    assert {j.field for j in jobs(fields=["name"])} == {"name"}
    assert {j.field for j in jobs(fields=["name", "title"])} == {"name", "title"}


def test_export_writes_chunks_with_an_empty_text(client, seed_dir, tmp_path, capsys):
    make_set("Moon 2027", [ev(f"Moon {n}", "x", day=n) for n in range(1, 6)])
    out = tmp_path / "todo"
    cli.translate_export(out, langs="lt", deck=["moon-2027"], fields="name", chunk=2)
    assert "wrote 5 texts in 3 files" in capsys.readouterr().out
    assert sorted(p.name for p in out.glob("*.jsonl")) == [
        "lt-moon-2027-001.jsonl", "lt-moon-2027-002.jsonl", "lt-moon-2027-003.jsonl",
    ]  # fmt: skip
    rows = [
        json.loads(line) for p in sorted(out.glob("*.jsonl")) for line in p.read_text().splitlines()
    ]
    assert {r["source"] for r in rows} == {f"Moon {n}" for n in range(1, 6)}
    assert {r["text"] for r in rows} == {""}  # never pre-filled with the English
    assert {(r["lang"], r["field"], r["country"]) for r in rows} == {("lt", "name", "WW")}


def test_import_chunks_then_load(client, seed_dir, tmp_path, capsys):
    make_set("Moon 2027", [ev("Full Moon", "The Moon is full.")])
    out = tmp_path / "todo"
    cli.translate_export(out, langs="lt")
    capsys.readouterr()
    # a blurb left empty is skipped quietly; one that lost a number is rejected
    fill(out, lambda r: "" if r["field"] == "blurb" else "LT " + r["source"])
    cli.translate_import(out)
    printed = capsys.readouterr().out
    assert "added 3" in printed and "1 left empty" in printed and "rejected" not in printed
    assert {j.field for j in jobs()} == {"blurb"}
    lt = json.loads((seed_dir / "lt.json").read_text())
    assert lt["origin"] == "machine:claude-code" and len(lt["strings"]) == 3
    # a fresh database gets the same rows from the memory alone
    with db.connect() as conn:
        conn.execute("DELETE FROM translations")
    cli.translate_load(langs="lt")
    assert {j.field for j in jobs()} == {"blurb"}


def test_the_commands_include_names_another_source_left_missing(client, seed_dir, tmp_path, capsys):
    make_set("Cities", [ev("Vilnius", "Capital of Lithuania.")])
    cli.translate_stats(langs="th", fields="name")
    assert "unique_texts 1" in capsys.readouterr().out  # a gap is reported, not hidden
    out = tmp_path / "todo"
    cli.translate_export(out, langs="th", fields="name")
    fill(out, lambda r: "วิลนีอุส")
    cli.translate_import(out)
    with db.connect() as conn:
        conn.execute("DELETE FROM translations")
    cli.translate_load(langs="th")
    assert ("event", "name", "th", "Vilnius") not in keyset(jobs(("th",), fill_names=True))


def test_import_rejects_checks_and_unknown_ids(client, seed_dir, tmp_path, capsys):
    make_set("Year 2027", [ev("Year 2027 Day", "In 2027.")])
    out = tmp_path / "todo"
    cli.translate_export(out, langs="lt", fields="name,description")
    capsys.readouterr()
    fill(out, lambda r: "Diena" if r["field"] == "name" else "Be metų.")  # the year is lost
    with (out / "lt-extra-001.jsonl").open("w") as fh:
        fh.write(json.dumps({"lang": "lt", "id": "0" * 16, "text": "Svetimas"}) + "\n")
    cli.translate_import(out, origin="machine:test")
    printed = capsys.readouterr().out
    assert "rejected lt" in printed and "1 not pending" in printed and "added 0" in printed
