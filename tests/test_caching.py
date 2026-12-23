"""Cache headers: what Cloudflare and browsers may keep, and that no cookie goes with it."""

import pytest
from conftest import login_as, logout, make_user

from celebratetoday import assets, db, services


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


def test_url_changes_with_the_content(tmp_path):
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
