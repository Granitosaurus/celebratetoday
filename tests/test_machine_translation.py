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
    assert translate.tier_langs("tier1")[:3] == ["lt", "lv", "et"]
    assert len(translate.tier_langs("tier1")) == 12
    assert "zh-Hans" in translate.tier_langs("tier2")
    assert translate.tier_langs("lt,de,lt") == ["lt", "de"]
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
            conn, event_id=e["id"], field="description", lang="lv", text="x", status="proposed"
        )
    got = keyset(jobs(("lt", "lv")))
    assert not any(t[1] == "name" and t[2] == "lt" for t in got)
    assert not any(t[1] == "description" and t[2] == "lt" for t in got)
    assert ("event", "description", "lv", "The Moon is full.") in got  # a proposal hides nothing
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


def test_cli_run_with_a_backend_then_load(client, seed_dir, monkeypatch, capsys):
    make_set("Moon 2027", [ev("Full Moon", "The Moon is full.")])
    calls = []

    def fake(**_):
        def go(items, lang):
            calls.append((lang, len(items)))
            return {it.hash: f"[{lang}] {it.text}" for it in items}

        go.origin = "machine:fake"
        return go

    monkeypatch.setitem(translate.BACKENDS, "fake", fake)
    cli.translate_run(langs="lt,lv", backend="fake")
    assert {lang for lang, _ in calls} == {"lt", "lv"}
    assert jobs(("lt", "lv")) == []
    assert json.loads((seed_dir / "lv.json").read_text())["origin"] == "machine:fake"
    # a fresh database gets the same rows from the memory alone, with no backend
    with db.connect() as conn:
        conn.execute("DELETE FROM translations")
    cli.translate_load(langs="lt,lv")
    assert jobs(("lt", "lv")) == []
    assert "saved 8 machine translations" in capsys.readouterr().out


def test_cli_export_import(client, seed_dir, tmp_path, capsys):
    make_set("Moon 2027", [ev("Full Moon", "The Moon is full.")])
    out = tmp_path / "todo.jsonl"
    cli.translate_export(out, langs="lt")
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert {r["text"] for r in rows} == {"Moon 2027", "A set.", "Full Moon", "The Moon is full."}
    done = tmp_path / "done.jsonl"
    done.write_text(
        "\n".join(
            json.dumps({**r, "text": "" if r["field"] == "blurb" else "LT " + r["text"]})
            for r in rows
        )
    )
    cli.translate_import(done, origin="machine:agent")
    printed = capsys.readouterr().out
    assert "rejected lt" in printed and "added 3" in printed
    assert {j.field for j in jobs()} == {"blurb"}
    lt = json.loads((seed_dir / "lt.json").read_text())
    assert lt["origin"] == "machine:agent" and len(lt["strings"]) == 3


def test_anthropic_backend_request_and_parse(monkeypatch):
    anthropic = pytest.importorskip("anthropic")
    sent = {}

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get_final_message(self):
            payload = json.loads(sent["messages"][0]["content"].split("\n", 1)[1])
            out = {"translations": [{"id": p["id"], "text": "LT " + p["text"]} for p in payload]}
            block = type("B", (), {"type": "text", "text": json.dumps(out)})
            return type("M", (), {"stop_reason": "end_turn", "content": [block]})

    class Client:
        def __init__(self, *a, **kw):
            self.messages = self

        def stream(self, **kw):
            sent.update(kw)
            return Stream()

    monkeypatch.setattr(anthropic, "Anthropic", Client)
    monkeypatch.setenv("CT_TRANSLATE_MODEL", "some-model")
    fn = translate.anthropic_backend()
    item = translate.Item("h1", "Pizza Day", "name", "official", "US")
    assert fn([item], "lt") == {"h1": "LT Pizza Day"}
    assert fn.origin == "machine:some-model"
    assert sent["model"] == "some-model" and "Lithuanian (lt)" in sent["system"]
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert '"country": "US"' in sent["messages"][0]["content"]
