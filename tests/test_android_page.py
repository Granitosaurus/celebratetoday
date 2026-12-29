"""/android: the public page about the Android app, and the welcome the app opens once."""


def test_public_page_has_the_download(client):
    r = client.get("/android")
    assert r.status_code == 200
    assert "Add the widget" in r.text
    assert "/releases/latest" in r.text
    assert "noindex" not in r.text
    assert "android_welcomed" not in r.headers.get("set-cookie", "")


def test_app_launch_welcomes_once_then_goes_to_the_front_page(client):
    first = client.get("/android?app=1", follow_redirects=False)
    assert first.status_code == 200
    assert "Add the widget" in first.text
    assert "/releases/latest" not in first.text  # already installed
    assert 'href="/"' in first.text
    assert "noindex" in first.text
    assert "android_welcomed=1" in first.headers["set-cookie"]

    again = client.get("/android?app=1", follow_redirects=False)
    assert again.status_code in (302, 303)
    assert again.headers["location"] == "/"
    # the public page still shows for someone who has seen the welcome
    assert client.get("/android").status_code == 200


def test_every_page_links_the_android_page(client):
    assert 'href="/android"' in client.get("/").text


def test_phone_menu_works_without_javascript(client):
    # the date, language and account fold behind a checkbox + label on phones (CSS only)
    page = client.get("/calendars").text
    assert 'id="dateline-more" class="burger-toggle"' in page
    assert 'for="dateline-more" class="burger"' in page


def test_admin_is_in_the_phone_menu_for_admins_only(client):
    from conftest import login_as, make_user

    from celebratetoday import db

    user = make_user()
    login_as(client, user)
    assert 'href="/admin"' not in client.get("/calendars").text
    with db.connect() as conn:
        conn.execute("UPDATE users SET is_admin = 1 WHERE id = ?", (user["id"],))
    menu = client.get("/calendars").text.split('<div class="tools">')[1].split("</header>")[0]
    assert 'href="/admin"' in menu
