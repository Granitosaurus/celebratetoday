"""`ct wikidata import`: reviewed Wikidata observances into the library."""


def _row(qid, name, month, day, scope="WW", pop=10, **kw):
    return {"qid": qid, "name": name, "emoji": "🏛", "month": month, "day": day, "year": None,
            "scope": scope, "tags": "culture", "description": "A day for museums everywhere.",
            "url": f"https://www.wikidata.org/wiki/{qid}", "popularity": pop, **kw}  # fmt: skip


def test_import_creates_links_boosts_and_retires(client):
    from celebratetoday import db, services

    with db.connect() as conn:
        chess = services.create_event(
            conn, None, {"name": "International Chess Day", "emoji": "♟", "month": 7, "day": 20},
            source="seed", status="public",
        )  # fmt: skip
        women = services.create_event(
            conn, None, {"name": "Women's Day", "emoji": "💐", "month": 3, "day": 8},
            source="seed", status="public",
        )  # fmt: skip
        spec = {
            "events": [
                _row("Q1", "International Museum Day", 5, 18, pop=59),
                _row("Q2", "International Chess Day", 7, 20, pop=30),  # already ours: linked
                _row("Q3", "Russia Day", 6, 12, scope="RU", tags="holiday history"),
            ],
            "duplicates": [
                {"qid": "Q4", "name": "Women's Day", "month": 3, "day": 8, "popularity": 154}
            ],  # fmt: skip
        }
        out = services.import_wikidata(conn, spec)
        assert out == {"created": 2, "updated": 0, "linked": 1, "boosted": 1, "missing": 0,
                       "retired": 0}  # fmt: skip
        assert services.import_wikidata(conn, spec)["created"] == 0  # idempotent
        museum = conn.execute("SELECT * FROM events WHERE wikidata = 'Q1'").fetchone()
        assert (museum["source"], museum["popularity"], museum["status"]) == (
            "wikidata",
            59,
            "public",
        )
        chess = services.get_event(conn, chess["id"])
        assert (chess["source"], chess["wikidata"], chess["popularity"]) == ("seed", "Q2", 30)
        assert services.get_event(conn, women["id"])["popularity"] == 154
        # the spec wins for its own events
        spec["events"][0]["description"] = "Museums open their doors and tell their stories."
        assert services.import_wikidata(conn, spec)["updated"] == 1
        # an event that left the spec goes, the linked library one stays
        spec["events"] = spec["events"][1:]
        assert services.import_wikidata(conn, spec)["retired"] == 1
        assert not conn.execute("SELECT 1 FROM events WHERE wikidata = 'Q1'").fetchone()
        assert services.get_event(conn, chess["id"])


def test_popularity_ranks_after_likes(client):
    from celebratetoday import db, services

    with db.connect() as conn:
        services.import_wikidata(conn, {"events": [
            _row("Q1", "Aardvark Day", 5, 18, pop=1),
            _row("Q2", "Zebra Day", 5, 18, pop=90),
        ]})  # fmt: skip
        services.fill_site_calendars(conn)
        _, rows = services.site_calendar_day(conn, "international", 5, 18, 2026)
        assert [e["name"] for e in rows] == ["Zebra Day", "Aardvark Day"]
