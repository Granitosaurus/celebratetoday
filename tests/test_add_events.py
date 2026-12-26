"""\"Add events\" on one's own calendar page."""

import pytest
from conftest import login_as, make_user
from test_flow import make_event, post

from celebratetoday import db, services
from celebratetoday.routes import pages


@pytest.fixture
def food(client):
    alice = make_user()
    with db.connect() as conn:
        c = services.create_calendar(conn, alice, "Food days")
    login_as(client, alice)
    return c


def test_an_empty_calendar_opens_the_panel_and_a_filled_one_offers_it(client, food):
    e = make_event(name="Soup Day", tags=["food"])
    url = services.calendar_url(food)
    page = client.get(url).text
    assert f'data-add-event="/api/events/{e["id"]}/clip"' in page
    r = post(client, "/clip", {"event_id": str(e["id"]), "calendar_id": str(food["id"]), "on": "1"})
    assert r.status_code in (302, 303)
    page = client.get(url).text
    assert "data-add-toggle" in page and "data-add-event" not in page
    panel = client.get(url + "?add=1").text.split('id="add-events"')[1].split("</section>")[0]
    assert 'aria-pressed="true"' in panel and "hidden>" not in panel.split("<form")[0]


def test_search_tag_and_pages(client, food, monkeypatch):
    make_event(name="Soup Day", tags=["food"])
    make_event(name="Chess Day", tags=["games"])
    make_event(name="Tea Day", tags=["food"])
    url = f"/calendars/{food['id']}/find"
    assert "Soup Day" in client.get(url, params={"find": "soup"}).text
    assert "Chess Day" not in client.get(url, params={"find": "soup"}).text
    assert "Chess Day" not in client.get(url, params={"tag": "food"}).text
    assert "No events match." in client.get(url, params={"find": "zzzz"}).text
    assert "<html" not in client.get(url).text
    monkeypatch.setattr(pages, "FIND", 2)
    first, second = client.get(url).text, client.get(url, params={"p": 2}).text
    assert first.count("data-add-event") == 2 and "data-find-more" in first and "p=2" in first
    assert second.count("data-add-event") == 1 and "data-find-more" not in second
    # the same without JavaScript
    page = client.get(services.calendar_url(food), params={"add": "1", "find": "chess"}).text
    panel = page.split('id="add-events"')[1].split("</section>")[0]
    assert "Chess Day" in panel and "Soup Day" not in panel and 'value="chess"' in panel


def test_the_owner_takes_events_out_and_duplicates(client, food):
    e = make_event(name="Soup Day")
    url = services.calendar_url(food)
    with db.connect() as conn:
        services.add_calendar_events(conn, make_owner(conn, food), food["id"], [e["id"]])
    days = client.get(url).text.split('id="calendar-days"')[1]
    assert f'data-remove-event="/api/events/{e["id"]}/clip"' in days and "Take out Soup Day" in days
    page = client.get(url).text
    assert ">Duplicate<" in page and "Copy to mine" not in page
    form = {"event_id": str(e["id"]), "calendar_id": str(food["id"]), "on": "0"}
    post(client, "/clip", form)  # without JavaScript
    with db.read() as conn:
        assert services.calendar_events(conn, food["id"]) == []


def make_owner(conn, c):
    return services.get_user(conn, c["owner_id"])


def test_only_the_owner_gets_it(client, food):
    alice = make_user()
    with db.connect() as conn:
        services.update_calendar(
            conn, alice, food["id"], title="Food days", blurb="", emoji_="",
            visibility="unlisted",
        )  # fmt: skip
    login_as(client, make_user("root@example.social", admin=True))
    page = client.get(services.calendar_url(food) + "?add=1")
    assert page.status_code == 200 and "add-events" not in page.text
    assert "Copy to mine" in page.text and "data-remove-event" not in page.text
    assert client.get(f"/calendars/{food['id']}/find").status_code == 404
