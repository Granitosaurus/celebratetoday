"""Link previews: the og: tags and the pictures at /card/."""

import html
import io
import re

import pytest
from conftest import login_as, make_user
from PIL import Image

from celebratetoday import cards, db, services


def og(page: str) -> dict[str, str]:
    found = re.findall(r'<meta (?:property|name)="((?:og|twitter):[^"]+)" content="([^"]*)"', page)
    assert len(found) == len(dict(found))  # nothing twice
    return {k: html.unescape(v) for k, v in found}


def picture(client, url: str) -> Image.Image:
    resp = client.get(url.removeprefix("http://testserver"))
    assert resp.status_code == 200, url
    assert resp.headers["content-type"] == "image/jpeg"
    im = Image.open(io.BytesIO(resp.content))
    assert im.size == (1200, 630)
    return im


def add_event(user, name='Friend\'s "Tea" Day', public=True, **data) -> dict:
    with db.connect() as conn:
        e = services.create_event(
            conn, user, {"name": name, "month": 7, "day": 20, "emoji": "🎉", **data}
        )
        if public:
            services.submit_event(conn, user, e["id"])
            services.review_event(conn, user, e["id"], True)
        return services.get_event(conn, e["id"])


def test_event_tags_and_card(client):
    e = add_event(make_user(admin=True), description="Put the kettle on & share.")
    tags = og(client.get(f"/e/{e['slug']}").text)
    assert tags["og:title"] == 'Friend\'s "Tea" Day · July 20'
    assert tags["og:description"] == "Put the kettle on & share."
    assert tags["og:url"] == f"http://testserver/e/{e['slug']}"
    assert tags["og:site_name"] == "celebratetoday.app"
    assert tags["og:locale"] == "en_US"
    assert tags["twitter:card"] == "summary_large_image"
    assert tags["og:image"].startswith(f"http://testserver/card/event/{e['slug']}.jpg?v=")
    picture(client, tags["og:image"])


def test_card_url_changes_with_the_event(client):
    user = make_user(admin=True)
    e = add_event(user)
    before = og(client.get(f"/e/{e['slug']}").text)["og:image"]
    with db.connect() as conn:
        services.update_event(conn, user, e["id"], {**e, "description": "New text."})
    assert og(client.get(f"/e/{e['slug']}").text)["og:image"] != before


def test_cards_are_cacheable_and_set_no_cookie(client):
    e = add_event(make_user(admin=True))
    for path in ("/card/site.jpg", f"/card/event/{e['slug']}.jpg", "/lt/card/day/07-20.jpg"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert "set-cookie" not in resp.headers
        assert "vary" not in resp.headers
        assert resp.headers["cache-control"].startswith("public")


def test_private_things_have_no_card_even_for_their_owner(client):
    alice = make_user()
    e = add_event(alice, public=False)
    with db.connect() as conn:
        c = services.create_calendar(conn, alice, "Secret", "", "🎉", "private")
        c = services.get_calendar(conn, c["id"])
    login_as(client, alice)
    assert client.get(f"/e/{e['slug']}").status_code == 200
    assert client.get(f"/card/event/{e['slug']}.jpg").status_code == 404
    path = services.calendar_url(c)
    assert client.get(path).status_code == 200
    assert client.get(f"/card{path}.jpg").status_code == 404


def test_link_only_calendar_has_a_card(client):
    alice = make_user()
    with db.connect() as conn:
        c = services.create_calendar(conn, alice, "Tea days", "All the tea.", "🎉", "unlisted")
        c = services.get_calendar(conn, c["id"])
    tags = og(client.get(services.calendar_url(c)).text)
    assert tags["og:description"] == "All the tea."
    assert "/card/user/alice@example.social/calendar/" in tags["og:image"]
    picture(client, tags["og:image"])


@pytest.mark.parametrize("path", ["/", "/events", "/calendars", "/about", "/terms", "/nope"])
def test_other_pages_use_the_site_card(client, path):
    tags = og(client.get(path).text)
    assert tags["og:title"] and tags["og:description"]
    assert "/card/site.jpg?v=" in tags["og:image"]


def test_day_and_month(client):
    add_event(make_user(admin=True), name="Tea Day")
    day = og(client.get("/07-20").text)
    assert day["og:title"] == "July 20 · special days"
    assert day["og:description"] == "Tea Day"
    picture(client, day["og:image"])
    month = og(client.get("/month/7").text)
    assert month["og:title"] == "July · special days"
    picture(client, month["og:image"])
    empty = og(client.get("/07-21").text)
    assert empty["og:description"]
    picture(client, empty["og:image"])


def test_a_dated_front_page_previews_as_that_day(client):
    add_event(make_user(admin=True), name="Tea Day")
    page = client.get("/?date=07-20").text
    tags = og(page)
    assert tags["og:url"] == "http://testserver/?date=07-20"
    assert tags["og:title"] == "July 20 · special days"
    assert tags["og:description"] == "Tea Day"
    assert "/card/day/07-20.jpg" in tags["og:image"]
    assert '<link rel="canonical" href="http://testserver/" />' in page
    assert og(client.get("/").text)["og:url"] == "http://testserver/"


def test_language_url(client):
    e = add_event(make_user(admin=True), name="Tea Day")
    tags = og(client.get(f"/lt/e/{e['slug']}").text)
    assert tags["og:locale"] == "lt_LT"
    assert tags["og:url"] == f"http://testserver/lt/e/{e['slug']}"
    assert "/lt/card/event/" in tags["og:image"]
    picture(client, tags["og:image"])


@pytest.mark.parametrize(
    "path", ["event/nope.jpg", "day/13-01.jpg", "day/07-20.png", "month/13.jpg", "calendar/no.jpg"]
)
def test_missing_cards(client, path):
    assert client.get(f"/card/{path}").status_code == 404


def test_text_the_fonts_lack():
    assert cards.drawable("Tarptautinė ačiū diena 🎉")
    assert not cards.drawable("วันสงกรานต์")
    assert not cards.drawable("🎉")
    thai, plain = cards.Card("วันสงกรานต์"), cards.Card("Songkran")
    assert cards.best(thai, plain) is plain
    assert cards.best(thai) == cards.site()
    half = cards.Card("Songkran", text="วันสงกรานต์")
    assert cards.best(half, plain) is plain
    assert cards.best(half) is half
    cards.render(half)


def test_any_length_fits():
    for title in ("A", "W" * 80, "word " * 40, "Ą" * 200):
        for text in ("", "text " * 100, "x" * 500):
            cards.render(cards.Card(title, kicker="k " * 99, text=text))


def test_an_unreadable_picture_is_left_out(tmp_path):
    broken = tmp_path / "broken.webp"
    broken.write_bytes(b"")
    assert cards.render(cards.Card("Tea Day", pictures=(str(broken),)))
