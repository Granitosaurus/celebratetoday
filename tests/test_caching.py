"""Cache headers: what Cloudflare and browsers may keep, and that no cookie goes with it."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import login_as, logout, make_user

from celebratetoday import assets, db, memo, services, web


def test_versioned_static_is_kept_for_a_year(client):
    url = assets.url("favicon.svg")
    assert "?v=" in url
    # an anonymous first visit would get the CSRF cookie, a login its session cookie again
    resp = client.get(url)
    assert resp.headers["cache-control"] == assets.VERSIONED
    assert "set-cookie" not in resp.headers
    login_as(client, make_user())
    assert "set-cookie" not in client.get(url).headers
    logout(client)


@pytest.mark.parametrize("query", ["", "?v=", "?v=0123456789"])
def test_other_static_requests_are_kept_for_a_day(client, query):
    resp = client.get("/static/favicon.svg" + query)
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == assets.UNVERSIONED
    assert "set-cookie" not in resp.headers


def test_url_changes_with_the_content(tmp_path, monkeypatch):
    monkeypatch.setattr(assets, "RECHECK_SECONDS", 0)
    file = tmp_path / "x.webp"
    file.write_bytes(b"one")
    before = assets.url("x.webp", file)
    file.write_bytes(b"other")
    assert assets.url("x.webp", file) != before
    assert assets.url("gone.webp") == "/static/gone.webp"


@pytest.mark.parametrize("path", ["/static/gone.webp", "/card/event/gone.jpg", "/e/gone"])
def test_errors_are_not_kept(client, path):
    resp = client.get(path)
    assert resp.status_code == 404
    assert resp.headers["cache-control"] == "no-store"


def test_pages_are_private_and_set_their_cookie(client):
    resp = client.get("/")
    assert resp.headers["cache-control"] == "private, no-cache"
    assert "set-cookie" in resp.headers
    assert assets.url("favicon.svg") in resp.text


@pytest.mark.parametrize("path", ["/robots.txt", "/sitemap.xml"])
def test_crawler_files_are_shared(client, path):
    resp = client.get(path)
    assert resp.headers["cache-control"] == "public, max-age=3600"
    assert "set-cookie" not in resp.headers


def test_json_is_shared_only_with_its_language_in_the_url(client):
    assert client.get("/today.json").headers["cache-control"] == "private, max-age=300"
    for path in ("/today.json?lang=lt", "/lt/today.json"):
        resp = client.get(path)
        assert resp.headers["cache-control"] == "public, max-age=300"
        assert "vary" not in resp.headers and "set-cookie" not in resp.headers


def test_export_is_shared_only_when_public_and_with_its_language(client):
    alice = make_user()
    with db.connect() as conn:
        public = services.create_calendar(conn, alice, "Tea days", "", "🎉", "unlisted")
        secret = services.create_calendar(conn, alice, "Secret", "", "🎉", "private")
    login_as(client, alice)
    url = f"/api/calendars/{public['id']}/export.json"
    assert client.get(url).headers["cache-control"] == "private, max-age=300"
    shared = client.get(url + "?lang=lt")
    assert shared.headers["cache-control"] == "public, max-age=300"
    assert "set-cookie" not in shared.headers
    own = client.get(f"/api/calendars/{secret['id']}/export.json?lang=lt")
    assert own.status_code == 200 and own.headers["cache-control"] == "private, no-store"


def test_a_file_is_not_looked_up_for_every_url(tmp_path):
    file = tmp_path / "x.webp"
    file.write_bytes(b"one")
    before = assets.url("x.webp", file)
    file.unlink()
    assert assets.url("x.webp", file) == before


def _calendar(user, *names, visibility="unlisted"):
    with db.connect() as conn:
        c = services.create_calendar(conn, user, "Tea days", "", "🎉", visibility)
        ids = [services.create_event(conn, user, _event(n))["id"] for n in names]
        services.add_calendar_events(conn, user, c["id"], ids)
        return services.get_calendar(conn, c["id"]), ids


def _event(name):
    return {"name": name, "emoji": "🎂", "month": 7, "day": 20}


def test_calendar_page_loads_its_events_once(client, monkeypatch):
    c, _ = _calendar(make_user(), "Green Tea Day", "Black Tea Day")
    url, loads, load = services.calendar_url(c), [], services.calendar_rows
    monkeypatch.setattr(services, "calendar_rows", lambda *a: loads.append(a) or load(*a))
    pages = [client.get(url + q).text for q in ("", "?story=0", "?story=1", "?y=2030")]
    assert all("Green Tea Day" in p and "Black Tea Day" in p for p in pages)
    assert len(loads) == 1


def test_calendar_page_shows_every_write_at_once(client):
    alice = make_user()
    c, ids = _calendar(alice, "Green Tea Day", "Black Tea Day")
    url = services.calendar_url(c)
    assert "Green Tea Day" in client.get(url).text
    with db.connect() as conn:
        services.remove_calendar_events(conn, alice, c["id"], [ids[0]])
    page = client.get(url).text
    assert "Green Tea Day" not in page and "Black Tea Day" in page
    with db.connect() as conn:
        conn.execute("UPDATE events SET name = 'Oolong Day' WHERE id = ?", (ids[1],))
    assert "Oolong Day" in client.get(url).text


def test_calendar_page_orders_a_day_by_stored_names(client):
    c, ids = _calendar(make_user(), "National Tea Day", "Oolong Day")
    with db.connect() as conn:  # library events lose their "National" on the page
        conn.execute("UPDATE events SET status = 'public', owner_id = NULL")
    days = client.get(services.calendar_url(c)).text.split('id="calendar-days"')[1]
    assert "National Tea" not in days and days.index("Tea Day") < days.index("Oolong Day")


def test_owner_and_visitor_do_not_share_the_day_list(client):
    alice = make_user()
    c, _ = _calendar(alice, "Green Tea Day")
    url = services.calendar_url(c)
    login_as(client, alice)
    assert "data-remove-event" in client.get(url).text
    logout(client)
    assert "data-remove-event" not in client.get(url).text
    login_as(client, alice)
    assert "data-remove-event" in client.get(url).text
    logout(client)


def test_remembered_calendar_stays_private(client):
    alice = make_user()
    c, _ = _calendar(alice, "Green Tea Day", visibility="private")
    url = services.calendar_url(c)
    login_as(client, alice)
    assert client.get(url).status_code == 200
    logout(client)
    assert client.get(url).status_code == 404


def test_memo_keeps_until_a_write_or_its_age(monkeypatch):
    m = memo.Memo(2)
    assert m.get("a", 1, lambda: "old") == "old"
    assert m.get("a", 1, lambda: "new") == "old"
    assert m.get("a", 2, lambda: "new") == "new"
    # a reader whose snapshot is from before the write must not put old data back
    assert m.get("a", 1, lambda: "old") == "new"
    monkeypatch.setattr(memo, "MAX_AGE_SECONDS", 0)
    assert m.get("a", 2, lambda: "newer") == "newer"


def test_memo_forgets_the_least_used():
    m = memo.Memo(2)
    for key in ("a", "b", "a", "c"):
        m.get(key, 0, lambda key=key: key)
    assert m.get("a", 0, lambda: "again") == "a"
    assert m.get("b", 0, lambda: "again") == "again"


def test_memo_loads_once_for_many_and_survives_an_error():
    m, loads, go = memo.Memo(2), [], threading.Event()

    def load():
        go.wait(5)
        loads.append(1)
        return "value"

    with ThreadPoolExecutor(8) as pool:
        got = [pool.submit(m.get, "a", 0, load) for _ in range(8)]
        go.set()
        assert {f.result() for f in got} == {"value"}
    assert len(loads) == 1
    with pytest.raises(ZeroDivisionError):
        m.get("b", 0, lambda: 1 / 0)
    assert m.get("b", 0, lambda: "fine") == "fine"


def test_pages_render_in_the_handlers_thread(client, monkeypatch):
    rendered, handled, init, make = [], [], web._Page.__init__, services.get_calendar_by_path

    def spy_init(self, *a, **k):
        init(self, *a, **k)
        rendered.append((threading.get_ident(), bool(self.content)))

    def spy_handler(*a):
        handled.append(threading.get_ident())
        return make(*a)

    monkeypatch.setattr(web._Page, "__init__", spy_init)
    monkeypatch.setattr(services, "get_calendar_by_path", spy_handler)
    c, _ = _calendar(make_user(), "Green Tea Day")
    resp = client.get(services.calendar_url(c))
    assert resp.headers["content-type"].startswith("text/html")
    assert rendered == [(handled[0], True)]
