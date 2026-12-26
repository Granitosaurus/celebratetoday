"""/calendars: the Public and Mine tabs."""

from conftest import login_as, make_user
from test_flow import make_event, post

from celebratetoday import db, services


def test_mine_lists_everything_i_made_clippings_first(client):
    alice, bob, e = make_user(), make_user("bob@example.social"), make_event()
    with db.connect() as conn:
        services.set_clip(conn, alice, e["id"], True)
        services.create_calendar(conn, alice, "Secret days")
        services.create_calendar(conn, alice, "Link days", visibility="unlisted")
        services.create_calendar(conn, bob, "Bob days", visibility="unlisted")
    login_as(client, alice)
    page = client.get("/calendars?tab=mine").text
    main = page.split("<main")[1].split("</main>")[0]
    assert main.index(">Clippings<") < main.index(">Secret days<")
    assert ">Link days<" in main and "Bob days" not in main
    assert ">private<" in main and ">link only<" in main and "/calendar/secret-days/edit" in main
    assert "Press ✂ Clip" not in main and 'id="new-calendar"' in main
    assert 'name="robots" content="noindex' in page
    public = client.get("/calendars").text.split("<main")[1].split("</main>")[0]
    assert "Secret days" not in public and "Link days" not in public
    assert 'id="new-calendar"' not in public and "/calendars?tab=mine" in public


def test_mine_explains_clippings_before_the_first_clip_and_to_visitors(client):
    visitor = client.get("/calendars?tab=mine")
    assert visitor.status_code == 200 and 'id="new-calendar"' not in visitor.text
    assert "next=%2Fcalendars%3Ftab%3Dmine" in visitor.text or (
        "next=/calendars%3Ftab%3Dmine" in visitor.text
    )
    login_as(client, make_user())
    assert "Press ✂ Clip" in client.get("/calendars?tab=mine").text


def test_a_new_calendar_that_fails_comes_back_to_the_form(client):
    login_as(client, make_user())
    r = post(client, "/my/calendars", {"title": " "})
    assert r.headers["location"] == "/calendars?tab=mine#new-calendar"
    assert "/calendars?tab=mine" in client.get("/my").text
