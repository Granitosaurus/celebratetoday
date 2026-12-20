"""Language selection: the resolver, /lt/ URLs, the footer picker, hreflang and feeds."""

import re

import pytest
from conftest import csrf, login_as, logout, make_user
from test_translations import CHESS, _translated_official

from celebratetoday import db, i18n, services, web

DAY = "/today.json?date=2027-07-20"


@pytest.fixture(autouse=True)
def _fresh_lang_cache():
    web.clear_lang_cache()
    yield
    web.clear_lang_cache()


# ------------------------------------------------------------------ Accept-Language


@pytest.mark.parametrize(
    ("header", "code"),
    [
        ("lt", "lt"),
        ("lt-LT,lt;q=0.9,en-US;q=0.8,en;q=0.7", "lt"),
        ("en-US,en;q=0.9,lt;q=0.8", "en"),  # English counts like any other language
        ("nl-NL,nl;q=0.9,th;q=0.5", "th"),  # unsupported ones are skipped
        ("th;q=0.5, lt;q=0.8", "lt"),  # q decides, not order
        ("th, lt", "th"),  # ties go to the earlier entry
        ("th-TH,th;q=0.9,en;q=0.5", "th"),
        ("zh-CN,zh;q=0.9", None),  # not offered
        ("zh-TW", None),
        ("lt;q=0, *", None),
        ("lt;q=abc", None),
        ("", None),
        (None, None),
    ],
)
def test_accept_language(header, code):
    assert i18n.parse_accept_language(header) == code


# ------------------------------------------------------------------ the resolver


def test_order_explicit_then_cookie_then_accept_language(client):
    _translated_official()
    assert client.get(DAY).json()["lang"] == "en"
    assert client.get(DAY, headers={"accept-language": "lt"}).json()["lang"] == "lt"
    client.cookies.set("lang", "th")
    assert client.get(DAY, headers={"accept-language": "lt"}).json()["lang"] == "th"
    assert client.get(DAY + "&lang=en", headers={"accept-language": "lt"}).json()["lang"] == "en"
    assert client.get("/lt" + DAY).json()["lang"] == "lt"  # a URL prefix is explicit too
    assert client.get("/lt" + DAY + "&lang=th").json()["lang"] == "th"  # ?lang= beats it
    client.cookies.set("lang", "xx")  # junk in the cookie is skipped, not an error
    assert client.get(DAY, headers={"accept-language": "lt"}).json()["lang"] == "lt"
    # an unsupported explicit value falls through to the preferences
    assert client.get(DAY + "&lang=nl", headers={"accept-language": "lt"}).json()["lang"] == "lt"


def test_account_language_beats_cookie_and_header_but_not_explicit(client):
    _translated_official()
    user = make_user()
    with db.connect() as conn:
        services.set_user_lang(conn, user["id"], "lt")
        cid = services.official_calendar(conn)["id"]
    login_as(client, user)
    client.cookies.set("lang", "en")
    url = f"/mytoday.json?date=2027-07-20&calendars={cid}"
    data = client.get(url, headers={"accept-language": "th"}).json()
    assert data["lang"] == "lt" and data["events"][0]["name"] == "Šachmatų diena"
    assert client.get(url + "&lang=th").json()["lang"] == "th"


def test_linked_device_reads_in_its_owners_language(client):
    _, official = _translated_official()
    user = make_user()
    link = client.post("/api/pebble/link").json()
    with db.connect() as conn:
        services.confirm_watch_link(conn, user, link["code"])
        services.set_user_lang(conn, user["id"], "lt")
    auth = {"authorization": f"Bearer {link['token']}", "accept-language": "th"}
    data = client.get(f"/mytoday.json?date=2027-07-20&calendars={official['id']}", headers=auth)
    assert data.json()["lang"] == "lt"
    export = client.get(f"/api/calendars/{official['id']}/export.json?year=2027", headers=auth)
    assert export.json()["lang"] == "lt"
    # what the watch or phone asks for explicitly still wins
    explicit = client.get(f"/api/calendars/{official['id']}/export.json?lang=en", headers=auth)
    assert "lang" not in explicit.json()
    # no account language: the device's Accept-Language is next
    with db.connect() as conn:
        services.set_user_lang(conn, user["id"], None)
    export = client.get(f"/api/calendars/{official['id']}/export.json?year=2027", headers=auth)
    assert export.json()["lang"] == "th"


def test_public_feeds_vary_unless_the_url_says(client):
    _, official = _translated_official()
    assert client.get(DAY).headers["vary"] == "Accept-Language, Cookie"
    assert "vary" not in client.get(DAY + "&lang=lt").headers
    assert "vary" not in client.get("/lt" + DAY).headers
    export = f"/api/calendars/{official['id']}/export.json"
    assert client.get(export).headers["vary"] == "Accept-Language, Cookie"
    assert "vary" not in client.get(export + "?lang=lt").headers


# ------------------------------------------------------------------ /lt/ URLs


def test_language_prefix_serves_every_page(client):
    chess, _ = _translated_official()
    assert "Šachmatų diena" in client.get("/lt/07-20").text
    assert "Šachmatų diena" in client.get(f"/lt/e/{chess['slug']}").text
    assert "Oficialus" in client.get("/lt/calendar/official").text
    assert client.get("/lt").status_code == 200
    assert client.get("/lt/").status_code == 200
    assert client.get("/LT/07-20").status_code == 200  # case doesn't matter
    th = client.get("/th/07-20")
    assert th.status_code == 200
    assert '<link rel="canonical" href="http://testserver/th/07-20" />' in th.text
    # /en/ is explicit English, and its canonical is the plain URL
    en = client.get("/en/07-20", headers={"accept-language": "lt"})
    assert CHESS["name"] in en.text
    assert '<link rel="canonical" href="http://testserver/07-20" />' in en.text
    # not a language the site is offered in: routed as before
    assert client.get("/nl/07-20").status_code == 404
    assert client.get("/pl/07-20").status_code == 404
    assert client.get("/static/app.js").status_code == 200


def test_plain_url_follows_preferences_with_canonical_to_the_language_url(client):
    _translated_official()
    page = client.get("/07-20", headers={"accept-language": "lt"})
    assert "Šachmatų diena" in page.text
    assert '<link rel="canonical" href="http://testserver/lt/07-20" />' in page.text
    assert page.headers["vary"] == "Accept-Language, Cookie"
    assert "vary" not in client.get("/lt/07-20").headers


def test_hreflang_only_for_languages_with_translations(client):
    _translated_official()
    page = client.get("/07-20").text
    assert '<link rel="alternate" hreflang="en" href="http://testserver/07-20" />' in page
    assert '<link rel="alternate" hreflang="lt" href="http://testserver/lt/07-20" />' in page
    assert '<link rel="alternate" hreflang="x-default" href="http://testserver/07-20" />' in page
    assert 'hreflang="th"' not in page  # nothing translated to Thai yet
    # a language with no translations is the English page again: not for search engines
    thai = client.get("/th/07-20").text
    assert 'name="robots" content="noindex' in thai and "hreflang" not in thai
    assert 'name="robots"' not in client.get("/lt/07-20").text
    # pages without translated content (about, forms) get no alternates
    about = client.get("/about").text
    assert "hreflang" not in about
    assert '<link rel="canonical" href="http://testserver/about" />' in about


def test_no_translations_no_hreflang(client):
    page = client.get("/").text
    assert "hreflang" not in page


# ------------------------------------------------------------------ the picker


def _pick(client, lang, next_url="/07-20"):
    return client.post(
        "/lang",
        data={"lang": lang, "next": next_url},
        headers={"x-csrftoken": csrf(client, "/about")},
        follow_redirects=False,
    )


def test_picker_sets_cookie_and_goes_to_the_language_url(client):
    _translated_official()
    r = _pick(client, "lt", "/events?q=chess&lang=th")
    assert r.status_code in (301, 302, 303)
    assert r.headers["location"] == "/lt/events?q=chess&lang=th"
    assert client.cookies.get("lang") == "lt"
    # the plain URL now follows the cookie, and the picker shows the choice
    page = client.get("/07-20")
    assert "Šachmatų diena" in page.text
    assert '<option value="lt" lang="lt" selected>' in page.text
    # English goes back to the plain URL and sticks
    r = _pick(client, "en")
    assert r.headers["location"] == "/07-20" and client.cookies.get("lang") == "en"
    assert CHESS["name"] in client.get("/07-20", headers={"accept-language": "lt"}).text
    # Automatic clears the cookie
    r = _pick(client, "")
    assert r.headers["location"] == "/07-20" and not client.cookies.get("lang")
    page = client.get("/07-20", headers={"accept-language": "lt"})
    assert "Šachmatų diena" in page.text and "Automatic (Lietuvių)" in page.text


def test_picker_saves_to_the_account(client):
    user = make_user()
    login_as(client, user)
    _pick(client, "th")
    with db.read() as conn:
        assert services.get_user(conn, user["id"])["lang"] == "th"
    assert '<option value="th" lang="th" selected>' in client.get("/about").text
    _pick(client, "not-a-language")  # anything unsupported means Automatic
    with db.read() as conn:
        assert services.get_user(conn, user["id"])["lang"] is None
    logout(client)


def test_picker_only_returns_to_local_pages(client):
    assert _pick(client, "lt", "https://evil.example/x").headers["location"] == "/lt/"
    assert _pick(client, "", "//evil.example").headers["location"] == "/"


def test_picker_needs_csrf(client):
    r = client.post("/lang", data={"lang": "lt", "next": "/"}, follow_redirects=False)
    assert r.status_code == 403


def test_picker_next_drops_lang_param_and_keeps_the_rest(client):
    page = client.get("/events?q=chess&lang=lt").text
    assert 'name="next" value="/events?q=chess"' in page
    assert 'name="next" value="/07-20"' in client.get("/lt/07-20").text


def test_migration_adds_user_lang(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    db.init_db(path)
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE users DROP COLUMN lang")
        conn.execute("PRAGMA user_version = 5")
    db.init_db(path)
    with sqlite3.connect(path) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        assert "lang" in cols
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION


def test_header_picker_offers_automatic_and_the_three_languages(client):
    page = client.get("/about").text
    header = page.split("</header>")[0]
    forms = re.findall(r'name="lang" value="([^"]*)"', header)
    assert forms == ["", "en", "lt", "th"]  # Automatic first, then every language on offer
    assert 'lang="th">ไทย</button>' in header and 'lang="lt">Lietuvių</button>' in header
    assert 'aria-current="true"' in header  # Automatic is the current choice
    assert re.search(r'<span class="hidden sm:inline text-xs uppercase">en</span>', header)
    # a saved choice is marked, and the button shows the language this page is in
    client.cookies.set("lang", "th")
    header = client.get("/about").text.split("</header>")[0]
    assert re.search(r'lang="th" class="menu-active" aria-current="true">ไทย', header)
    assert ">th</span>" in header
    # an explicit URL language shows in the button without changing the saved choice
    header = client.get("/lt/about").text.split("</header>")[0]
    assert ">lt</span>" in header and 'class="menu-active"' in header.split('lang="th"')[1][:60]
