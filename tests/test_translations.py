"""Content translations: source_lang, the translations table, and ?lang= on the read paths."""

import sqlite3

import pytest
from conftest import login_as, make_user

from celebratetoday import db, i18n, services
from celebratetoday.config import LANGUAGES, settings

CHESS = {
    "name": "International Chess Day",
    "emoji": "♟",
    "month": 7,
    "day": 20,
    "description": "The day FIDE was founded.",
}


def make_event(**kw):
    with db.connect() as conn:
        return services.create_event(conn, None, {**CHESS, **kw}, status="public")


def make_official(events):
    with db.connect() as conn:
        c = services.create_calendar(conn, None, "Official", "Every day", "🎉", "unlisted")
        for e in events:
            conn.execute(
                "INSERT INTO calendar_events (calendar_id, event_id, created_at) VALUES (?, ?, ?)",
                (c["id"], e["id"], db.iso(db.now())),
            )
        return services.get_calendar(conn, c["id"])


def save(**kw):
    with db.connect() as conn:
        return services.save_translation(conn, **kw)


# ------------------------------------------------------------------ languages


def test_language_list():
    assert i18n.SOURCE_LANG == "en"
    tier1 = {c for c, (_, t) in LANGUAGES.items() if t == 1}
    tier2 = {c for c, (_, t) in LANGUAGES.items() if t == 2}
    assert tier1 == {"lt", "lv", "et", "pl", "cs", "sk", "hu", "hr", "bg", "el", "sv", "fi"}
    assert tier2 == {"es", "pt", "de", "fr", "it", "ja", "zh-Hans", "ko", "id", "th"}


@pytest.mark.parametrize(
    "value, code",
    [
        ("lt", "lt"),
        ("LT", "lt"),
        (" lt ", "lt"),
        ("pt-BR", "pt"),
        ("pt_BR", "pt"),
        ("en-GB", "en"),
        ("zh-Hans", "zh-Hans"),
        ("zh-hans-CN", "zh-Hans"),
        ("zh", "zh-Hans"),
        ("zh-CN", "zh-Hans"),
        ("zh-TW", None),
        ("zh-Hant", None),
        ("nl", None),
        ("", None),
        (None, None),
        ("lt;drop", None),
        ("x" * 50, None),
    ],
)
def test_normalize_lang(value, code):
    assert i18n.normalize_lang(value) == code


# ------------------------------------------------------------------ schema


def test_migration_from_v4_defaults_to_english(tmp_path):
    """An existing v4 database gets source_lang = 'en' on every event and calendar."""
    path = tmp_path / "old.sqlite3"
    old = db.SCHEMA.split("-- Translated text of one field")[0]
    old = "\n".join(line for line in old.splitlines() if "source_lang" not in line)
    assert "source_lang" not in old
    with sqlite3.connect(path) as conn:
        conn.executescript(old)
        conn.execute("PRAGMA user_version = 4")
        conn.execute(
            "INSERT INTO events (slug, name, month, day, created_at, updated_at)"
            " VALUES ('chess', 'Chess', 7, 20, 'x', 'x')"
        )
        conn.execute(
            "INSERT INTO calendars (slug, title, created_at, updated_at)"
            " VALUES ('official', 'Official', 'x', 'x')"
        )
    db.init_db(path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION >= 5
        assert conn.execute("SELECT source_lang FROM events").fetchone()[0] == "en"
        assert conn.execute("SELECT source_lang FROM calendars").fetchone()[0] == "en"
        assert conn.execute("SELECT COUNT(*) FROM translations").fetchone()[0] == 0


def test_new_rows_are_english_unless_told(client):
    e = make_event()
    assert e["source_lang"] == "en"
    lt = make_event(name="Joninės", month=6, day=24, source_lang="LT")
    assert lt["source_lang"] == "lt"
    with db.connect() as conn:
        with pytest.raises(services.InputError):
            services.create_event(conn, None, {**CHESS, "day": 21, "source_lang": "nl"})
        c = services.create_calendar(conn, None, "Kalendorius", source_lang="lt")
        assert c["source_lang"] == "lt"


def test_a_row_names_exactly_one_target(client):
    e = make_event()
    c = make_official([e])
    with db.connect() as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO translations (event_id, calendar_id, field, lang, text, created_at,"
            " updated_at) VALUES (?, ?, 'name', 'lt', 'x', 'x', 'x')",
            (e["id"], c["id"]),
        )


# ------------------------------------------------------------------ writing


def test_machine_and_approved_are_one_each_proposals_pile_up(client):
    e = make_event()
    first = save(event_id=e["id"], field="name", lang="lt", text="Šachmatų diena", status="machine")
    again = save(
        event_id=e["id"], field="name", lang="lt", text="Šachmatų diena!", status="machine"
    )
    assert again["id"] == first["id"]
    assert first["source_hash"] == services.source_hash("International Chess Day")
    save(event_id=e["id"], field="name", lang="lt", text="A", status="proposed")
    save(event_id=e["id"], field="name", lang="lt", text="B", status="proposed")
    admin = make_user("root@example.social", admin=True)
    ok = save(
        event_id=e["id"],
        field="name",
        lang="lt",
        text="Tarptautinė šachmatų diena",
        status="approved",
        origin="web",
        author_id=admin["id"],
        reviewed_by=admin["id"],
    )
    assert ok["reviewed_at"] and ok["origin"] == "web"
    with db.read() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM translations GROUP BY status ORDER BY status"
        ).fetchall()
    assert rows == [
        {"status": "approved", "n": 1},
        {"status": "machine", "n": 1},
        {"status": "proposed", "n": 2},
    ]


def test_save_refuses_bad_input(client):
    e = make_event()
    c = make_official([e])
    bad = [
        {"event_id": e["id"], "field": "title"},  # a calendar field
        {"calendar_id": c["id"], "field": "name"},  # an event field
        {"event_id": e["id"], "field": "name", "lang": "nl"},  # unsupported
        {"event_id": e["id"], "field": "name", "lang": "en"},  # the source language
        {"event_id": e["id"], "field": "name", "text": "   "},
        {"event_id": e["id"], "field": "name", "status": "rejected"},
        {"event_id": 999, "field": "name"},
    ]
    for kw in bad:
        with pytest.raises(services.InputError):
            save(**{"lang": "lt", "text": "x", "status": "machine", **kw})
    with pytest.raises(ValueError):
        save(field="name", lang="lt", text="x", status="machine")


def test_translations_go_with_their_event(client):
    owner = make_user()
    with db.connect() as conn:
        e = services.create_event(conn, owner, {**CHESS, "name": "Mine"})
    save(event_id=e["id"], field="name", lang="de", text="Meins", status="proposed")
    with db.connect() as conn:
        services.delete_event(conn, owner, e["id"])
        assert conn.execute("SELECT COUNT(*) AS n FROM translations").fetchone()["n"] == 0


# ------------------------------------------------------------------ reading


def test_fallback_is_approved_then_machine_then_source(client):
    a, b, c = make_event(), make_event(name="Moon Day", day=21), make_event(name="Sun", day=22)
    save(event_id=a["id"], field="name", lang="lt", text="Mašininis", status="machine")
    save(event_id=a["id"], field="name", lang="lt", text="Patvirtintas", status="approved")
    save(event_id=a["id"], field="description", lang="lt", text="FIDE diena", status="machine")
    save(event_id=b["id"], field="name", lang="lt", text="Mėnulio diena", status="machine")
    save(event_id=c["id"], field="name", lang="lt", text="Pasiūlymas", status="proposed")
    with db.read() as conn:
        rows = [services.get_event(conn, x["id"]) for x in (a, b, c)]
        services.translate_events(conn, rows, "lt")
    assert [(r["name"], r["lang"]) for r in rows] == [
        ("Patvirtintas", "lt"),
        ("Mėnulio diena", "lt"),
        ("Sun", "en"),  # proposals are never shown
    ]
    assert rows[0]["description"] == "FIDE diena"
    assert rows[1]["description"] == CHESS["description"]  # per field: no translation, source


def test_source_language_needs_no_query(client):
    e = make_event()
    save(event_id=e["id"], field="name", lang="lt", text="Šachmatai", status="approved")
    with db.read() as conn:
        rows = [services.get_event(conn, e["id"])]
        queries: list[str] = []
        conn.set_trace_callback(queries.append)
        services.translate_events(conn, rows, "en")
        conn.set_trace_callback(None)
    assert queries == [] and rows[0]["name"] == CHESS["name"]


def test_one_query_for_a_whole_list(client):
    events = [make_event(name=f"Day {i}", day=1 + i) for i in range(30)]
    for e in events:
        save(event_id=e["id"], field="name", lang="fi", text=f"Päivä {e['day']}", status="machine")
    with db.read() as conn:
        rows = [services.get_event(conn, e["id"]) for e in events]
        queries: list[str] = []
        conn.set_trace_callback(queries.append)
        services.translate_events(conn, rows, "fi")
        conn.set_trace_callback(None)
    assert len(queries) == 1
    assert rows[5]["name"] == "Päivä 6"


def test_an_event_written_in_lithuanian_can_be_read_in_english(client):
    e = make_event(name="Joninės", month=6, day=24, source_lang="lt")
    save(event_id=e["id"], field="name", lang="en", text="Midsummer", status="approved")
    with db.read() as conn:
        lt_rows = [services.get_event(conn, e["id"])]
        services.translate_events(conn, lt_rows, "lt")
        en_rows = [services.get_event(conn, e["id"])]
        services.translate_events(conn, en_rows, "en")
    assert (lt_rows[0]["name"], lt_rows[0]["lang"]) == ("Joninės", "lt")
    assert (en_rows[0]["name"], en_rows[0]["lang"]) == ("Midsummer", "en")


# ------------------------------------------------------------------ endpoints


def _translated_official():
    chess = make_event()
    official = make_official([chess])
    save(event_id=chess["id"], field="name", lang="lt", text="Šachmatų diena", status="approved")
    save(event_id=chess["id"], field="description", lang="lt", text="FIDE.", status="machine")
    save(calendar_id=official["id"], field="title", lang="lt", text="Oficialus", status="approved")
    return chess, official


def test_today_json_lang(client):
    chess, official = _translated_official()
    plain = client.get("/today.json?date=2027-07-20").json()
    assert plain["lang"] == "en"
    assert plain["events"][0]["name"] == CHESS["name"]
    data = client.get("/today.json?date=2027-07-20&lang=lt").json()
    assert data["lang"] == "lt"
    assert data["calendars"][0]["name"] == "Oficialus"
    ev = data["events"][0]
    assert (ev["name"], ev["description"]) == ("Šachmatų diena", "FIDE.")
    assert ev["url"] == settings.url(f"/e/{chess['slug']}")  # links don't change
    # an unsupported language is English, not an error; region tags reduce
    assert client.get("/today.json?date=2027-07-20&lang=nl").json()["lang"] == "en"
    assert client.get("/today.json?date=2027-07-20&lang=lt-LT").json()["lang"] == "lt"


def test_mytoday_json_lang(client):
    _translated_official()
    user = make_user()
    login_as(client, user)
    with db.read() as conn:
        cid = services.official_calendar(conn)["id"]
    data = client.get(f"/mytoday.json?date=2027-07-20&calendars={cid}&lang=LT").json()
    assert data["lang"] == "lt"
    assert data["events"][0]["name"] == "Šachmatų diena"


def test_export_lang(client):
    _, official = _translated_official()
    plain = client.get(f"/api/calendars/{official['id']}/export.json?year=2027").json()
    assert "lang" not in plain and plain["days"]["07-20"][0]["n"] == CHESS["name"]
    data = client.get(f"/api/calendars/{official['id']}/export.json?year=2027&lang=lt").json()
    assert data["lang"] == "lt" and data["name"] == "Oficialus"
    assert data["days"]["07-20"][0]["n"] == "Šachmatų diena"


def test_pages_lang(client):
    chess, _ = _translated_official()
    plain = client.get("/07-20")
    assert CHESS["name"] in plain.text and 'name="robots"' not in plain.text
    page = client.get("/07-20?lang=lt")
    assert "Šachmatų diena" in page.text
    # indexable under its language URL (see test_language.py for hreflang and noindex)
    assert 'name="robots"' not in page.text
    assert '<link rel="canonical" href="http://testserver/lt/07-20" />' in page.text
    assert "Šachmatų diena" in client.get(f"/e/{chess['slug']}?lang=lt").text
    cal = client.get("/calendar/official?lang=lt").text
    assert "Oficialus" in cal and "Šachmatų diena" in cal
    assert "Šachmatų diena" in client.get("/today?day=07-20&lang=lt").text


def test_edit_form_keeps_the_source_text(client):
    """Editing works on the source text, whatever language the visitor reads in."""
    admin = make_user("root@example.social", admin=True)
    chess, _ = _translated_official()
    login_as(client, admin)
    form = client.get(f"/e/{chess['slug']}/edit?lang=lt").text
    assert f'value="{CHESS["name"]}"' in form


# ------------------------------------------------------------------ stale sources


def _read_lt(event_id):
    with db.read() as conn:
        (row,) = services.translate_events(conn, [services.get_event(conn, event_id)], "lt")
    return row


def _edit(event_id, **changes):
    admin = make_user("admin@example.social", admin=True)
    with db.connect() as conn:
        e = services.get_event(conn, event_id)
        services.update_event(conn, admin, event_id, {**e, **changes})


def test_machine_translation_of_an_edited_source_is_not_shown(client):
    e = make_event()
    save(event_id=e["id"], field="name", lang="lt", text="Šachmatų diena", status="machine")
    save(event_id=e["id"], field="description", lang="lt", text="FIDE diena", status="machine")
    assert _read_lt(e["id"])["name"] == "Šachmatų diena"
    _edit(e["id"], name="World Chess Day")
    row = _read_lt(e["id"])
    assert row["name"] == "World Chess Day"  # name was edited: the source text
    assert row["description"] == "FIDE diena"  # the description wasn't: still translated
    # saving the machine row again for the new source brings it back
    save(
        event_id=e["id"], field="name", lang="lt", text="Pasaulio šachmatų diena", status="machine"
    )
    assert _read_lt(e["id"])["name"] == "Pasaulio šachmatų diena"


def test_approved_translation_stays_after_the_source_is_edited(client):
    e = make_event()
    save(event_id=e["id"], field="name", lang="lt", text="Šachmatai", status="approved")
    _edit(e["id"], name="International Chess Day!")
    assert _read_lt(e["id"])["name"] == "Šachmatai"


def test_approved_beats_a_stale_machine_row(client):
    e = make_event()
    save(event_id=e["id"], field="name", lang="lt", text="Mašininis", status="machine")
    save(event_id=e["id"], field="name", lang="lt", text="Patvirtintas", status="approved")
    _edit(e["id"], name="Chess Day")
    assert _read_lt(e["id"])["name"] == "Patvirtintas"


def test_stale_machine_row_is_hidden_in_the_json_too(client):
    chess, _ = _translated_official()
    _edit(chess["id"], name="Chess Day", description="Changed.")
    ev = client.get("/today.json?date=2027-07-20&lang=lt").json()["events"][0]
    assert ev["name"] == "Šachmatų diena"  # approved: kept
    assert ev["description"] == "Changed."  # machine, source edited: the source text


# ------------------------------------------------------------------ lang attributes


def test_translated_fields_say_so_and_the_rest_stays_english(client):
    """The page chrome is English, so only the fields we translated carry lang and
    translate="no" (a browser's own translation would garble them); the untranslated
    description beside a translated name doesn't claim to be Lithuanian."""
    chess = make_event()
    make_official([chess])
    save(event_id=chess["id"], field="name", lang="lt", text="Šachmatų diena", status="approved")
    for url in (f"/e/{chess['slug']}?lang=lt", "/calendar/official?lang=lt", "/07-20?lang=lt"):
        page = client.get(url).text
        assert '<html lang="en">' in page
        assert 'lang="lt" translate="no">Šachmatų diena</' in page, url
        assert 'lang="lt" translate="no">The day FIDE was founded.' not in page
    english = client.get(f"/e/{chess['slug']}").text
    assert ' lang="lt" translate="no"' not in english


def test_lang_attrs_for_an_event_written_in_another_language(client):
    e = make_event(name="Joninės", month=6, day=24, source_lang="lt", description="")
    page = client.get(f"/e/{e['slug']}").text
    assert ' lang="lt">Joninės</h1>' in page
    # translated to English: shown as English, nothing to mark
    save(event_id=e["id"], field="name", lang="en", text="Midsummer", status="approved")
    page = client.get(f"/e/{e['slug']}?lang=en").text
    assert '<h1 class="font-display text-3xl leading-tight">Midsummer</h1>' in page
