"""Interface text in other languages: the catalog lookup and its fallbacks, plural forms,
which pages are shown translated, extraction from the templates, and the `ct ui` commands."""

import json

import pytest
from conftest import login_as, make_user
from markupsafe import Markup

from celebratetoday import cli, dates, db, i18n, services, ui

LT = {
    "Events": "Renginiai",
    "Calendars": "Kalendoriai",
    "Log in": "Prisijungti",
    "Add Yours": "Pridėkite savo",
    "{n} event || {n} events": {
        "one": "{n} renginys",
        "few": "{n} renginiai",
        "many": "{n} renginio",
        "other": "{n} renginių",
    },
    "Be the first: {link}.": "Būkite pirmi: {link}.",
}


# A string the templates still pass through tn(): the one plural left once the pages stopped
# printing event counts.
UNREVIEWED = "{n} of your own events aren't in the library; an admin looks at those before listing."


@pytest.fixture
def ui_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(ui, "UI_DIR", tmp_path)
    ui.catalog.cache_clear()
    yield tmp_path
    ui.catalog.cache_clear()


def write_catalog(ui_dir, lang="lt", strings=LT):
    (ui_dir / f"{lang}.json").write_text(json.dumps({"lang": lang, "strings": strings}))
    ui.catalog.cache_clear()


def make_event(**kw):
    data = {"name": "International Chess Day", "emoji": "♟", "month": 7, "day": 20}
    with db.connect() as conn:
        return services.create_event(conn, None, {**data, **kw}, status="public")


# ------------------------------------------------------------------ lookup


def test_tr_translates_and_falls_back_to_the_english(ui_dir):
    write_catalog(ui_dir)
    assert ui.tr("lt", "Log in") == "Prisijungti"
    assert ui.tr("lt", "A new string") == "A new string"  # not in the catalog yet
    assert ui.tr("th", "Log in") == "Log in"  # no catalog for the language
    assert ui.tr("en", "Log in") == "Log in"
    assert ui.tr("lt", "Hello {name}", name="Jonas") == "Hello Jonas"


def test_a_bad_catalog_entry_never_breaks_a_page(ui_dir):
    write_catalog(ui_dir, strings={"Hello {name}": "Labas {vardas}"})
    assert ui.tr("lt", "Hello {name}", name="Jonas") == "Hello Jonas"


def test_plural_forms_follow_the_language(ui_dir):
    write_catalog(ui_dir)
    one, other = "{n} event", "{n} events"
    got = {n: ui.trn("lt", one, other, n) for n in (1, 2, 5, 9, 10, 11, 21, 22, 30)}
    assert got[1] == "1 renginys" and got[21] == "21 renginys"
    assert got[2] == "2 renginiai" and got[5] == "5 renginiai" and got[9] == "9 renginiai"
    assert got[22] == "22 renginiai"
    assert got[10] == "10 renginių" and got[11] == "11 renginių" and got[30] == "30 renginių"
    assert ui.trn("lt", one, other, 1.5) == "1.5 renginio"  # fractions are `many`
    # English, and a language without a catalog, use the source forms
    assert ui.trn("en", one, other, 1) == "1 event" and ui.trn("en", one, other, 3) == "3 events"
    assert ui.trn("th", one, other, 2) == "2 events"


def test_plural_categories_come_from_cldr():
    assert ui.plural_forms("en") == ["one", "other"]
    assert ui.plural_forms("lt") == ["one", "few", "many", "other"]
    assert ui.plural_forms("th") == ["other"]
    assert ui.plural_forms("en") == ["one", "other"] and ui.plural_forms("lt")[1] == "few"


def test_th_keeps_a_link_and_escapes_other_values(ui_dir):
    write_catalog(ui_dir)
    link = Markup('<a href="/x">pridėkite</a>')
    assert str(ui.th_for("lt", "Be the first: {link}.", link=link)) == (
        'Būkite pirmi: <a href="/x">pridėkite</a>.'
    )
    assert "&lt;b&gt;" in str(ui.th_for("lt", "Hi {who}", who="<b>"))


# ------------------------------------------------------------------ which pages


def test_page_lang_needs_a_catalog_and_a_converted_template(ui_dir):
    assert ui.page_lang("lt", "index.html.jinja") == "en"  # no catalog yet
    write_catalog(ui_dir)
    assert ui.page_lang("lt", "index.html.jinja") == "lt"
    assert ui.page_lang("lt", "about.html.jinja") == "en"  # legal pages stay English
    assert ui.page_lang("en", "index.html.jinja") == "en"
    assert ui.page_lang("th", "index.html.jinja") == "en"


def test_a_translated_page_says_so_and_the_rest_stays_english(client, ui_dir):
    write_catalog(ui_dir)
    make_event()
    home = client.get("/lt/")
    assert '<html lang="lt">' in home.text
    assert "Prisijungti" in home.text and "Renginiai" in home.text
    assert "Pridėkite savo" in home.text
    # the pages that stay English (about, terms) say so
    about = client.get("/lt/about")
    assert '<html lang="en">' in about.text and "Prisijungti" not in about.text
    # a page without content still follows the visitor's language
    assert '<html lang="lt">' in client.get("/lt/auth/login").text
    # plain English is untouched
    english = client.get("/")
    assert '<html lang="en">' in english.text and "Log in" in english.text


def test_lang_attrs_are_relative_to_the_page_language(client, ui_dir):
    write_catalog(ui_dir)
    e = make_event(description="The day FIDE was founded.")
    with db.connect() as conn:
        services.save_translation(
            conn,
            event_id=e["id"],
            field="name",
            lang="lt",
            text="Šachmatų diena",
            status="approved",
        )
    page = client.get(f"/lt/e/{e['slug']}").text
    assert '<html lang="lt">' in page
    assert "Šachmatų diena</h1>" in page and ' lang="lt" translate="no"' not in page
    assert ' lang="en">The day FIDE was founded.</p>' in page  # English text on a Lithuanian page


# ------------------------------------------------------------------ dates and numbers


def test_dates_in_another_language():
    assert dates.label(12, 26) == "December 26"  # English unchanged
    assert dates.label(12, 26, "lt") == "gruodžio 26 d."
    assert dates.month_name(12, "lt") == "gruodis"
    assert dates.month_abbr(12) == "Dec" and dates.month_abbr(12, "lt")
    assert dates.weekday_heads() == ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
    assert dates.weekday_heads("lt")[0] == "Pr" and len(dates.weekday_heads("th")) == 7


# ------------------------------------------------------------------ extraction and checks


def test_templates_extract_cleanly():
    entries, problems = ui.extract()
    assert problems == []
    keys = {e.key for e in entries}
    assert "Log in" in keys and f"{UNREVIEWED} || {UNREVIEWED}" in keys
    assert "culture" in keys  # tag names come from services.TAGS
    assert all(e.id for e in entries) and len({e.id for e in entries}) == len(entries)


def test_extract_reports_a_call_it_cannot_read(tmp_path, monkeypatch):
    (tmp_path / "bad.html.jinja").write_text("{{ t(some_variable) }} {{ t('Fine') }}")
    monkeypatch.setattr(ui, "TEMPLATES_DIR", tmp_path)
    entries, problems = ui.extract()
    assert [e.source for e in entries if e.where.startswith("bad")] == ["Fine"]
    assert len(problems) == 1 and "bad.html.jinja:1" in problems[0]


@pytest.mark.parametrize(
    "source, text, ok",
    [
        ("Log in", "Prisijungti", True),
        ("Log in", "", False),
        ("Log in", None, False),
        ("{n} events", "{n} renginių", True),
        ("{n} events", "daug renginių", False),  # lost the placeholder
        ("{n} events", "{count} renginių", False),  # renamed it
        ("Hello", "<b>Labas</b>", False),  # added markup
        ("Hello", "Labas " * 40, False),  # far too long
        ("Save", "  Išsaugoti  ", True),
    ],
)
def test_check(source, text, ok):
    assert (ui.check(source, text) is not None) is ok


def test_a_plural_form_may_leave_out_the_count():
    assert ui.check("{n} event", "vienas renginys", other="{n} events") == "vienas renginys"
    assert ui.check("{n} event", "{date} x", other="{n} events") is None


# ------------------------------------------------------------------ the commands


def test_export_fill_import_round_trip(client, ui_dir, tmp_path, capsys):
    out = tmp_path / "todo"
    cli.ui_export(out, langs="lt")
    rows = [json.loads(line) for line in (out / "lt.jsonl").read_text().splitlines()]
    plural = next(r for r in rows if r["source"] == UNREVIEWED)
    assert plural["forms"] == ["one", "few", "many", "other"] and plural["text"] == {}
    assert next(r for r in rows if r["source"] == "Log in")["text"] == ""

    def fill(r):
        if r["source"] == "Log in":
            return "Prisijungti"
        if "forms" in r:
            return {c: r["source"].replace("{n}", "{n} x") for c in r["forms"]}
        if r["source"] == "Clip":
            return "Iškirpti {oops}"  # bad: placeholder invented
        return ""

    (out / "lt.jsonl").write_text(
        "\n".join(json.dumps({**r, "text": fill(r)}, ensure_ascii=False) for r in rows)
    )
    capsys.readouterr()
    cli.ui_import(out)
    printed = capsys.readouterr().out
    assert "rejected lt 'Clip'" in printed
    assert ui.catalog("lt")["Log in"] == "Prisijungti"
    assert isinstance(ui.catalog("lt")[f"{UNREVIEWED} || {UNREVIEWED}"], dict)
    assert "Clip" not in ui.catalog("lt")
    assert len(ui.missing("lt")) < len(rows)
    # a second export only asks for what is still missing
    cli.ui_export(out, langs="lt")
    again = [json.loads(line) for line in (out / "lt.jsonl").read_text().splitlines()]
    assert all(r["source"] != "Log in" for r in again) and len(again) == len(ui.missing("lt"))


def test_import_skips_ids_that_are_no_longer_strings(client, ui_dir, tmp_path, capsys):
    out = tmp_path / "todo"
    out.mkdir()
    (out / "lt.jsonl").write_text(
        json.dumps({"lang": "lt", "id": "0" * 16, "source": "Gone", "text": "Dingo"}) + "\n"
    )
    cli.ui_import(out)
    assert "1 not current" in capsys.readouterr().out
    assert not (ui_dir / "lt.json").exists()


def test_ui_check_flags_unused_and_broken_entries(client, ui_dir, capsys):
    write_catalog(ui_dir, strings={"Log in": "Prisijungti", "Old text": "Senas tekstas"})
    with pytest.raises(SystemExit):
        cli.ui_check()
    assert "unused entry 'Old text'" in capsys.readouterr().out
    write_catalog(ui_dir, strings={"Log in": "Prisijungti"})
    cli.ui_check()
    assert "ok:" in capsys.readouterr().out


def test_the_site_is_unchanged_without_a_catalog(client):
    """Every converted page renders the same English with no catalog, in every language."""
    e = make_event()
    for url in ("/", "/today", "/07-20", f"/e/{e['slug']}", "/lt/", "/lt/07-20"):
        page = client.get(url)
        assert page.status_code == 200 and '<html lang="en">' in page.text, url
    assert "Add Yours" in client.get("/lt/").text
    assert i18n.SOURCE_LANG == "en"


def test_the_shipped_catalogs_match_the_templates():
    """What `ct ui check` does, on the real files in seed/translations/ui/: no entry for English
    that is gone from the templates, placeholders and plural forms intact. Fails the build when
    someone edits a template string and leaves its translation behind."""
    from pathlib import Path

    real = Path(ui.__file__).resolve().parent.parent / "seed" / "translations" / "ui"
    entries = {e.key: e for e in ui.extract()[0]}
    files = sorted(real.glob("*.json"))
    assert files, "no catalogs shipped"
    for path in files:
        body = json.loads(path.read_text())
        assert body["lang"] == path.stem
        for key, value in body["strings"].items():
            assert key in entries, f"{path.name}: unused entry {key!r}"
            assert ui.check_entry(entries[key], value) is not None, f"{path.name}: {key!r}"
        for key, value in body["strings"].items():
            if isinstance(value, dict):
                assert set(value) == set(ui.plural_forms(path.stem)), f"{path.name}: {key!r}"


def test_a_placeholder_may_be_called_anything(ui_dir):
    """`{lang}`, `{text}` and `{n}` are ordinary names, whatever the helpers' own arguments are."""
    write_catalog(ui_dir, strings={"Pick {lang} for {text}": "Rinkitės {lang}: {text}"})
    assert ui.tr("lt", "Pick {lang} for {text}", lang="lt", text="x") == "Rinkitės lt: x"
    assert str(ui.th_for("lt", "Pick {lang}", lang="<b>")) == "Pick &lt;b&gt;"


# ------------------------------------------------------------------ messages from Python


class FakeRequest:
    def __init__(self):
        self.session = {}


def test_input_error_keeps_its_english_and_its_parameters():
    err = services.InputError("“{name}” already exists on that day.", name="Chess {Day}")
    assert str(err) == "“Chess {Day}” already exists on that day."  # braces in values are fine
    assert err.template == "“{name}” already exists on that day." and err.params == {
        "name": "Chess {Day}"
    }
    plain = services.InputError("Pick a date.")
    assert str(plain) == "Pick a date." and plain.params == {}


def test_flash_is_translated_where_it_is_shown(ui_dir):
    from celebratetoday import web

    write_catalog(
        ui_dir,
        strings={
            "Welcome, {name}!": "Sveiki, {name}!",
            "Pick a date.": "Pasirinkite datą.",
            "{n} done || {n} done": {
                "one": "{n} atlikta",
                "few": "{n} atlikti",
                "many": "{n}",
                "other": "{n} atlikta",
            },
        },
    )
    req = FakeRequest()
    web.flash(req, "Welcome, {name}!", "success", name="Jonas")
    web.flash(req, services.InputError("Pick a date."), "error")
    web.flash(req, ("{n} done", "{n} done"), "info", n=3)
    web.flash(req, "Not in the catalog.", "info")
    queued = req.session["flash"]
    assert [f["message"] for f in queued] == [
        "Welcome, Jonas!",
        "Pick a date.",
        "3 done",
        "Not in the catalog.",
    ]
    assert [web._shown_message(f, "lt")["message"] for f in queued] == [
        "Sveiki, Jonas!", "Pasirinkite datą.", "3 atlikti", "Not in the catalog.",
    ]  # fmt: skip
    assert [web._shown_message(f, "en")["message"] for f in queued][0] == "Welcome, Jonas!"
    # a message queued before this change (no template) is shown as it is
    assert web._shown_message({"message": "Old.", "kind": "info"}, "lt")["message"] == "Old."


def test_a_message_with_a_brace_in_it_never_breaks_a_page(ui_dir):
    write_catalog(ui_dir)
    assert ui.tr("lt", "Name {x} here") == "Name {x} here"  # no values: returned as it is


def test_python_messages_are_extracted():
    entries, problems = ui.extract()
    assert problems == []
    keys = {e.key for e in entries}
    for key in (
        "Pick a date.",
        "No such event.",
        "No such calendar.",
        "“{name}” already exists on that day.",
        "Welcome, {name}!",
        "Added {n} event to “{title}”. || Added {n} events to “{title}”.",
    ):
        assert key in keys, key
    assert next(e for e in entries if e.key == "Pick a date.").where.startswith("services.py")


def test_a_translated_flash_appears_on_the_next_page(client, ui_dir):
    write_catalog(ui_dir, strings={"Welcome, {name}!": "Sveiki, {name}!", "Log in": "Prisijungti"})
    user = make_user()
    # a flash queued in the session shows on the next converted page, in that page's language
    flash = {
        "message": "Welcome, Jonas!",
        "kind": "success",
        "key": "Welcome, {name}!",
        "params": {"name": "Jonas"},
    }
    login_as(client, user)
    client.set_session_data({"user_id": user["id"], "flash": [flash]})
    page = client.get("/lt/")
    assert "Sveiki, Jonas!" in page.text


def test_the_country_filter_is_translated(client, ui_dir):
    write_catalog(ui_dir, strings={"Worldwide": "Visame pasaulyje"})
    page = client.get("/lt/events").text
    assert ">Visame pasaulyje</option>" in page
    assert ">Worldwide</option>" not in page
