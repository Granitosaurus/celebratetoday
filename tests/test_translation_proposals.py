"""Translation proposals and their review (phase 4 of the i18n roadmap)."""

import pytest
from conftest import csrf, login_as, logout, make_user

from celebratetoday import db, services
from celebratetoday.config import settings

CHESS = {
    "name": "International Chess Day",
    "emoji": "♟",
    "month": 7,
    "day": 20,
    "description": "The day FIDE was founded.",
}


def make_event(user=None, status="public", **kw):
    with db.connect() as conn:
        return services.create_event(conn, user, {**CHESS, **kw}, status=status)


def propose(user, target_id, lang="lt", kind="event", **texts):
    with db.connect() as conn:
        return services.propose_translation(
            conn, user, kind=kind, target_id=target_id, lang=lang, texts=texts
        )


def review(user, tid, approve=True, text=None):
    with db.connect() as conn:
        return services.review_translation(conn, user, tid, approve, text)


def shown(event_id, lang="lt"):
    with db.read() as conn:
        e = services.get_event(conn, event_id)
        return services.translate_events(conn, [e], lang)[0]


def post(client, path, data=None):
    return client.post(
        path, data=data or {}, headers={"x-csrftoken": csrf(client)}, follow_redirects=False
    )


# ------------------------------------------------------------------ services


def test_proposal_waits_for_an_admin_on_library_events(client):
    e = make_event()
    bob = make_user("bob@example.social")
    rows = propose(bob, e["id"], name="Tarptautinė šachmatų diena")
    assert [r["status"] for r in rows] == ["proposed"]
    assert rows[0]["author_id"] == bob["id"] and rows[0]["origin"] == "web"
    assert shown(e["id"])["name"] == CHESS["name"]  # nobody sees a proposal

    with pytest.raises(services.InputError):
        review(bob, rows[0]["id"])  # not bob's to review
    admin = make_user("root@example.social", admin=True)
    done = review(admin, rows[0]["id"])
    assert done["status"] == "approved" and done["reviewed_by"] == admin["id"]
    assert done["author_id"] == bob["id"]  # the author stays on the shown text
    assert shown(e["id"])["name"] == "Tarptautinė šachmatų diena"


def test_approved_beats_machine_and_replaces_older_approved(client):
    e = make_event()
    with db.connect() as conn:
        services.save_translation(
            conn, event_id=e["id"], field="name", lang="lt", text="Machine", status="machine"
        )
    assert shown(e["id"])["name"] == "Machine"
    bob = make_user("bob@example.social")
    admin = make_user("root@example.social", admin=True)
    first = propose(bob, e["id"], name="Pirmas")[0]
    second = propose(bob, e["id"], name="Antras")[0]
    review(admin, first["id"])
    assert shown(e["id"])["name"] == "Pirmas"
    review(admin, second["id"], text="  Antras, pataisytas ")
    assert shown(e["id"])["name"] == "Antras, pataisytas"
    with db.read() as conn:
        rows = conn.execute(
            "SELECT status, text FROM translations WHERE event_id = ? ORDER BY id", (e["id"],)
        ).fetchall()
    assert [(r["status"], r["text"]) for r in rows] == [
        ("machine", "Machine"),
        ("approved", "Antras, pataisytas"),
    ]


def test_rejected_text_cannot_be_proposed_again(client):
    e = make_event()
    bob = make_user("bob@example.social")
    admin = make_user("root@example.social", admin=True)
    t = propose(bob, e["id"], name="Blogai")[0]
    assert review(admin, t["id"], approve=False)["status"] == "rejected"
    with pytest.raises(services.InputError, match="Nothing new"):
        propose(bob, e["id"], name="Blogai")
    with pytest.raises(services.InputError, match="no longer waiting"):
        review(admin, t["id"])  # already decided


def test_owner_reviews_their_own_events_and_is_approved_at_once(client):
    alice = make_user("alice@example.social")
    mine = make_event(alice, status="private", name="Alice's day")
    # a private event in a public calendar can be seen, so proposed on
    with db.connect() as conn:
        c = services.create_calendar(conn, alice, "Alice", "", "🎉", "unlisted")
        services.add_calendar_events(conn, alice, c["id"], [mine["id"]])
    bob = make_user("bob@example.social")
    t = propose(bob, mine["id"], name="Alisos diena")[0]
    assert t["status"] == "proposed"
    with db.read() as conn:
        assert [r["id"] for r in services.translation_queue(conn, alice)] == [t["id"]]
        assert services.translation_queue(conn, alice, as_admin=True) == []
    review(alice, t["id"])
    assert shown(mine["id"])["name"] == "Alisos diena"
    # the owner's own text needs nobody's review
    own = propose(alice, mine["id"], lang="th", name="วันของอลิซ")[0]
    assert own["status"] == "approved" and own["reviewed_by"] == alice["id"]


def test_owner_of_a_library_event_goes_through_the_admin(client):
    alice = make_user("alice@example.social")
    e = make_event(alice, status="public")
    t = propose(alice, e["id"], name="Šachmatai")[0]
    assert t["status"] == "proposed"
    with pytest.raises(services.InputError):
        review(alice, t["id"])
    admin = make_user("root@example.social", admin=True)
    with db.read() as conn:
        assert [r["id"] for r in services.translation_queue(conn, admin, as_admin=True)] == [
            t["id"]
        ]


def test_cannot_propose_on_what_you_cannot_see(client):
    alice = make_user("alice@example.social")
    secret = make_event(alice, status="private", name="Secret")
    bob = make_user("bob@example.social")
    with pytest.raises(services.InputError, match="No such event"):
        propose(bob, secret["id"], name="Paslaptis")
    with pytest.raises(services.InputError, match="No such event"):
        propose(None, make_event()["id"], name="x")


def test_proposal_validation(client):
    e = make_event()
    bob = make_user("bob@example.social")
    with pytest.raises(services.InputError, match="supported"):
        propose(bob, e["id"], lang="nl", name="x")
    with pytest.raises(services.InputError, match="written in"):
        propose(bob, e["id"], lang="en", name="x")
    with pytest.raises(services.InputError, match="only"):
        propose(bob, e["id"], title="x")
    with pytest.raises(services.InputError, match="Nothing new"):
        propose(bob, e["id"], name="   ")
    # an empty source field has nothing to translate
    bare = make_event(name="Bare", description="")
    with pytest.raises(services.InputError, match="Nothing new"):
        propose(bob, bare["id"], description="Aprašymas")


def test_calendar_proposals(client):
    alice = make_user("alice@example.social")
    with db.connect() as conn:
        c = services.create_calendar(conn, alice, "Chess", "Games", "♟", "unlisted")
        site = services.create_calendar(conn, None, "Site", "Ours", "🎉", "unlisted")
    bob = make_user("bob@example.social")
    t = propose(bob, c["id"], kind="calendar", title="Šachmatai", blurb="Žaidimai")
    assert len(t) == 2
    review(alice, t[0]["id"])
    with db.read() as conn:
        row = services.translate_calendars(conn, [services.get_calendar(conn, c["id"])], "lt")[0]
    assert row["title"] == "Šachmatai" and row["blurb"] == "Games"
    s = propose(bob, site["id"], kind="calendar", title="Svetainė")[0]
    with pytest.raises(services.InputError):
        review(alice, s["id"])


def test_daily_limit_and_open_cap(client, monkeypatch):
    monkeypatch.setattr(settings, "translations_per_day", 2)
    e = make_event()
    bob = make_user("bob@example.social")
    propose(bob, e["id"], name="Vienas", description="Du")
    with pytest.raises(services.InputError, match="today's limit"):
        propose(bob, e["id"], lang="th", name="หนึ่ง")
    admin = make_user("root@example.social", admin=True)
    for text in ("หนึ่ง", "สอง", "สาม"):  # admins are exempt (and approved at once)
        assert propose(admin, e["id"], lang="th", name=text)[0]["status"] == "approved"

    monkeypatch.setattr(settings, "translations_per_day", 1000)
    monkeypatch.setattr(services, "MAX_OPEN_PROPOSALS", 3)
    with pytest.raises(services.InputError, match="waiting for review"):
        propose(bob, e["id"], lang="th", name="หนึ่ง", description="สอง")


def test_tokens_record_and_trusted_tokens_approve(client):
    """Token viewers (PR #16) act as their owner, never as an admin."""
    e = make_event()
    bob = make_user("bob@example.social")
    viewer = {**bob, "is_admin": 0, "token_id": 7, "trust": "standard"}
    t = propose(viewer, e["id"], name="Per žetoną")[0]
    assert t["status"] == "proposed" and t["token_id"] == 7
    admin = make_user("root@example.social", admin=True)
    trusted = {**admin, "is_admin": 0, "token_id": 9, "trust": "trusted"}
    t2 = propose(trusted, e["id"], lang="th", name="เชื่อถือได้")[0]
    assert t2["status"] == "approved" and t2["token_id"] == 9


def test_withdraw_and_my_proposals(client):
    e = make_event()
    bob = make_user("bob@example.social")
    t = propose(bob, e["id"], name="Atsiimsiu")[0]
    eve = make_user("eve@example.social")
    with db.connect() as conn:
        assert [r["id"] for r in services.my_proposals(conn, bob)] == [t["id"]]
        with pytest.raises(services.InputError):
            services.withdraw_translation(conn, eve, t["id"])
        services.withdraw_translation(conn, bob, t["id"])
        assert services.my_proposals(conn, bob) == []


def test_queue_flags_a_changed_source_and_hides_banned_authors(client):
    e = make_event()
    bob = make_user("bob@example.social")
    admin = make_user("root@example.social", admin=True)
    propose(bob, e["id"], description="Senas faktas")
    with db.connect() as conn:
        services.admin_set_description(conn, e["id"], "A new fact.", overwrite=True)
        (row,) = services.translation_queue(conn, admin, as_admin=True)
        assert row["stale"] and row["source_text"] == "A new fact."
        assert row["target_url"] == services.event_url(e)
        services.set_banned(conn, bob["acct"], True)
        assert services.translation_queue(conn, admin, as_admin=True) == []


def test_curated_calendars_reference_library_events(client):
    """A curated set reuses the library event (a user's approved one too), so a translation
    added to it shows in the set without copying anything."""
    alice = make_user("alice@example.social")
    e = make_event(alice, status="public")
    with db.connect() as conn:
        c, created, _ = services.import_calendar_spec(
            conn, {"title": "Games", "events": [{**CHESS}]}
        )
        assert created == 0
        services.save_translation(
            conn, event_id=e["id"], field="name", lang="lt", text="Šachmatai", status="approved"
        )
        (row,) = services.translate_events(conn, services.calendar_events(conn, c["id"]), "lt")
    assert row["id"] == e["id"] and row["name"] == "Šachmatai"


# ------------------------------------------------------------------ pages


def test_propose_page_and_review_flow(client):
    e = make_event()
    bob = make_user("bob@example.social")
    assert client.get(f"/translate/event/{e['id']}", follow_redirects=False).status_code in (
        302,
        303,
    )  # login first
    login_as(client, bob)
    assert "Translate" in client.get(f"/e/{e['slug']}").text
    page = client.get(f"/translate/event/{e['id']}?lang=lt")
    assert page.status_code == 200 and "Send for review" in page.text
    assert client.get("/translate/user/1").status_code == 404
    assert client.get("/translate/event/99999").status_code == 404

    r = post(client, f"/translate/event/{e['id']}", {"lang": "lt", "name": "", "was_name": ""})
    assert r.status_code in (302, 303)  # nothing changed
    r = post(
        client,
        f"/translate/event/{e['id']}",
        {"lang": "lt", "name": "Šachmatų diena", "was_name": "", "description": ""},
    )
    assert r.headers["location"] == f"/translate/event/{e['id']}?lang=lt"
    assert "waiting for review" in client.get(r.headers["location"]).text
    assert "Šachmatų diena" in client.get("/my/translations").text
    with db.read() as conn:
        (t,) = conn.execute("SELECT id FROM translations WHERE status = 'proposed'").fetchall()

    # bob can't review it; the admin page 404s for him
    r = post(client, "/translations/review", {"decision": f"approve:{t['id']}"})
    assert r.status_code in (302, 303)
    assert shown(e["id"])["name"] == CHESS["name"]
    assert client.get("/admin/translations").status_code == 404

    logout(client)
    admin = make_user("root@example.social", admin=True)
    login_as(client, admin)
    queue = client.get("/admin/translations?lang=lt")
    assert queue.status_code == 200 and "Šachmatų diena" in queue.text
    r = post(
        client,
        "/translations/review",
        {"decision": "approve", f"t_{t['id']}": "on", f"text_{t['id']}": "Šachmatų diena!"},
    )
    assert r.status_code in (302, 303)
    assert shown(e["id"])["name"] == "Šachmatų diena!"
    assert "Šachmatų diena!" in client.get(f"/e/{e['slug']}?lang=lt").text


def test_calendar_page_links_to_translate(client):
    alice = make_user("alice@example.social")
    with db.connect() as conn:
        c = services.create_calendar(conn, alice, "Chess", "Games", "♟", "unlisted")
    login_as(client, make_user("bob@example.social"))
    assert f"/translate/calendar/{c['id']}" in client.get(services.calendar_url(c)).text
    page = client.get(f"/translate/calendar/{c['id']}?lang=th")
    assert page.status_code == 200 and "Games" in page.text
