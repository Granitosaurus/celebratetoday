"""Sources on event pages: `ct sources import`, `services.event_sources`, seed/sources.json."""

import json

from conftest import login_as, make_user

from celebratetoday import cli, db, services

WIKI = "https://en.wikipedia.org/wiki/"


def _event(conn, name="Boxing Day", url="", source="thereisadayforthat", **kw):
    row = {"name": name, "emoji": "🎁", "month": 12, "day": 26, "url": url, **kw}
    return services.create_event(conn, None, row, source=source, status="public")


def _row(*sources, name="Boxing Day"):
    return {"name": name, "month": 12, "day": 26, "year": None,
            "sources": [{"title": t, "url": u} for t, u in sources]}  # fmt: skip


def test_import_syncs_to_the_file(client):
    with db.connect() as conn:
        e = _event(conn)
        spec = {"events": [
            _row(("Boxing Day", WIKI + "Boxing_Day"), ("Official", "https://boxing.example/")),
            _row(("Nope", WIKI + "Nope"), name="Not Here Day"),
        ]}  # fmt: skip
        assert services.import_sources(conn, spec) == {"events": 1, "changed": 1, "missing": 1}
        assert services.import_sources(conn, spec)["changed"] == 0
        assert [s["title"] for s in services.event_sources(conn, e)] == ["Boxing Day", "Official"]
        spec["events"][0]["sources"].reverse()  # the order counts
        assert services.import_sources(conn, spec)["changed"] == 1
        assert services.event_sources(conn, e)[0]["title"] == "Official"
        assert services.import_sources(conn, {})["changed"] == 1
        assert services.event_sources(conn, e) == []


def test_a_calendar_gives_its_events_the_same_sources(client):
    event = {"name": "Jonas", "emoji": "", "month": 6, "day": 24}
    with db.connect() as conn:
        services.import_calendar_spec(conn, {"title": "Name Days: X", "events": [event]})
        sources = [{"title": "Name day", "url": WIKI + "Name_day"}]
        services.import_sources(conn, {"calendars": {"name-days-x": sources, "gone": sources}})
        e = services.get_event_by_slug(conn, "jonas")
        assert [s["url"] for s in services.event_sources(conn, e)] == [WIKI + "Name_day"]


def test_the_page_lists_sources_and_not_the_import(client):
    with db.connect() as conn:
        e = _event(conn, url="https://www.un.org/en/x")
        services.import_sources(conn, {"events": [
            _row(("Boxing Day", WIKI + "Boxing_Day"),
                 ("Antra Kalėdų diena", "https://lt.wikipedia.org/wiki/Kal%C4%97dos"))
        ]})  # fmt: skip
        bare = _event(conn, name="Goof Off Day")
    page = client.get(services.event_url(e)).text
    assert "Sources" in page and "Boxing Day</span> · Wikipedia" in page
    assert '<span lang="lt">Antra Kalėdų diena</span>' in page
    assert "United Nations" in page
    assert "thereisadayforthat" not in page
    page = client.get(services.event_url(bare)).text
    assert "Sources" not in page and "thereisadayforthat" not in page


def test_the_events_own_link_is_not_repeated(client):
    with db.connect() as conn:
        e = _event(conn, url=WIKI + "Martyrs%27_Day")
        services.import_sources(conn, {"events": [_row(("Martyrs' Day", WIKI + "Martyrs'_Day"))]})
        assert len(services.event_sources(conn, e)) == 1


def test_a_persons_link_is_marked_as_theirs(client):
    user = make_user()
    with db.connect() as conn:
        row = {"name": "My Day", "emoji": "🎁", "month": 1, "day": 2, "url": "https://me.example/"}
        e = services.create_event(conn, user, row)
    login_as(client, user)
    page = client.get(services.event_url(e)).text
    assert '<a class="link" href="https://me.example/" rel="noopener nofollow ugc">' in page


def test_the_shipped_file_is_clean():
    spec = json.loads((cli.SEED / "sources.json").read_text())
    keys = [(r["name"], r["month"], r["day"], r["year"]) for r in spec["events"]]
    assert len(keys) == len(set(keys))
    for sources in [*spec["calendars"].values(), *(r["sources"] for r in spec["events"])]:
        assert sources and len({s["url"] for s in sources}) == len(sources)
        for s in sources:
            assert services.clean_url(s["url"]) == s["url"] and s["title"].strip()
