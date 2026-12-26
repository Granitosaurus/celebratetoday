"""Personal access tokens, the /api/v1 read routes and the MCP endpoint at /mcp."""

import json
import sqlite3

import pytest
from conftest import csrf, login_as, make_user

from celebratetoday import db, services
from celebratetoday.routes import agent

CHESS = {"name": "International Chess Day", "emoji": "♟", "month": 7, "day": 20}
PROTOCOL = "2025-06-18"


@pytest.fixture(autouse=True)
def _fresh_limits():
    agent.limiter.reset()
    yield
    agent.limiter.reset()


def make_event(user=None, status="public", **kw):
    with db.connect() as conn:
        return services.create_event(conn, user, {**CHESS, **kw}, status=status)


def make_calendar(user, title, visibility, events):
    with db.connect() as conn:
        c = services.create_calendar(conn, user, title, "", "📅", visibility)
        services.add_calendar_events(conn, user, c["id"], [e["id"] for e in events])
        return services.get_calendar(conn, c["id"])


def new_token(user, **kw) -> str:
    with db.connect() as conn:
        return services.create_access_token(conn, user, "agent", **kw)[1]


def auth(token: str) -> dict:
    return {"authorization": f"Bearer {token}"}


# ------------------------------------------------------------------ the tokens


def test_token_page_creates_shows_once_and_revokes(client):
    alice = make_user()
    login_as(client, alice)
    r = client.post(
        "/my/tokens",
        data={"name": "Translator"},
        headers={"x-csrftoken": csrf(client, "/my/tokens")},
    )
    assert r.status_code == 200
    token = r.text.split('value="ctp_')[1].split('"')[0]
    token = "ctp_" + token
    assert r.headers["cache-control"] == "no-store"
    with db.read() as conn:
        rows = services.user_access_tokens(conn, alice["id"])
        stored = conn.execute("SELECT token_hash FROM access_tokens").fetchone()["token_hash"]
    assert [t["name"] for t in rows] == ["Translator"]
    assert token not in stored  # only the hash is kept
    page = client.get("/my/tokens").text
    assert "Translator" in page and token not in page and rows[0]["prefix"] in page
    assert client.get("/api/v1/me", headers=auth(token)).status_code == 200

    r = client.post(
        f"/my/tokens/{rows[0]['id']}/revoke",
        headers={"x-csrftoken": csrf(client, "/my/tokens")},
        follow_redirects=False,
    )
    assert r.status_code in (302, 303)
    assert client.get("/api/v1/me", headers=auth(token)).status_code == 401


def test_trust_and_rate_rules(client):
    alice = make_user()
    admin = make_user("root@example.social", admin=True)
    with db.connect() as conn:
        with pytest.raises(services.InputError):
            services.create_access_token(conn, alice, "x", trust="trusted")
        row, _ = services.create_access_token(conn, alice, "x", rate_limit=500)
        assert row["rate_limit"] == services.TOKEN_RATE_DEFAULT  # ignored for non-admins
        row, token = services.create_access_token(conn, admin, "x", "trusted", rate_limit=500)
        assert (row["trust"], row["rate_limit"]) == ("trusted", 500)
        with pytest.raises(services.InputError):
            services.create_access_token(conn, admin, "x", rate_limit=10_000)
        with pytest.raises(services.InputError):
            services.create_access_token(conn, alice, "   ")
    me = client.get("/api/v1/me", headers=auth(token)).json()
    assert me["token"] == {"name": "x", "trust": "trusted", "rate_limit": 500}
    with db.connect() as conn:  # demoted: the token keeps working, but not as trusted
        services.set_admin(conn, admin["acct"], False)
    assert client.get("/api/v1/me", headers=auth(token)).json()["token"]["trust"] == "standard"


def test_migration_from_v13_adds_access_tokens(tmp_path):
    path = tmp_path / "old.sqlite3"
    old = db.SCHEMA.split("-- Personal access tokens")[0]
    with sqlite3.connect(path) as conn:
        conn.executescript(old)
        conn.execute("PRAGMA user_version = 13")
    db.init_db(path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 14
        assert conn.execute("SELECT COUNT(*) FROM access_tokens").fetchone()[0] == 0


def test_token_count_is_capped(client):
    alice = make_user()
    for _ in range(services.MAX_ACCESS_TOKENS):
        new_token(alice)
    with pytest.raises(services.InputError):
        new_token(alice)


def test_banned_owner_or_bad_tokens_are_refused(client):
    alice = make_user()
    token = new_token(alice)
    for bad in ("", "Bearer nope", "Bearer ctp_nope", f"Token {token}"):
        r = client.get("/api/v1/me", headers={"authorization": bad})
        assert r.status_code == 401
        assert "error" in r.json()
    with db.connect() as conn:
        services.set_banned(conn, alice["acct"], True)
    assert client.get("/api/v1/me", headers=auth(token)).status_code == 401


def test_watch_tokens_are_not_access_tokens(client):
    alice = make_user()
    link = client.post("/api/pebble/link").json()
    with db.connect() as conn:
        services.confirm_watch_link(conn, alice, link["code"])
    assert client.get("/api/v1/me", headers=auth(link["token"])).status_code == 401


def test_rate_limit_per_token(client):
    admin = make_user("root@example.social", admin=True)
    slow = new_token(admin, rate_limit=2)
    other = new_token(admin, rate_limit=2)
    assert client.get("/api/v1/me", headers=auth(slow)).status_code == 200
    assert client.get("/api/v1/me", headers=auth(slow)).status_code == 200
    r = client.get("/api/v1/me", headers=auth(slow))
    assert r.status_code == 429 and "2 requests a minute" in r.json()["error"]
    assert client.get("/api/v1/me", headers=auth(other)).status_code == 200


def test_api_answers_are_never_cached(client):
    token = new_token(make_user())
    assert client.get("/api/v1/me", headers=auth(token)).headers["cache-control"] == "no-store"
    r = client.get("/api/v1/me")
    assert r.status_code == 401 and r.headers["cache-control"] == "no-store"
    r = client.get("/api/v1/events/999999", headers=auth(token))
    assert r.status_code == 404 and r.headers["cache-control"] == "no-store"


def test_last_used_is_recorded(client):
    alice = make_user()
    token = new_token(alice)
    client.get("/api/v1/me", headers=auth(token))
    with db.read() as conn:
        assert services.user_access_tokens(conn, alice["id"])[0]["last_used_at"]


# ------------------------------------------------------------------ the read API


def test_search_sees_library_and_own_events_only(client):
    alice, bob = make_user(), make_user("bob@example.social")
    make_event()
    make_event(alice, status="private", name="Alice Chess Club Day")
    make_event(bob, status="private", name="Bob Chess Secret Day")
    token = new_token(alice)
    r = client.get("/api/v1/events", params={"q": "chess"}, headers=auth(token))
    names = {e["name"] for e in r.json()["events"]}
    assert names == {"International Chess Day", "Alice Chess Club Day"}
    assert r.json()["total"] == 2
    e = r.json()["events"][0]
    assert e["page"].startswith("http://testserver/e/") and "description" in e
    r = client.get("/api/v1/events", params={"month": 1}, headers=auth(token))
    assert r.json()["events"] == []


def test_get_event_hides_other_peoples_private_events(client):
    alice, bob = make_user(), make_user("bob@example.social")
    public = make_event()
    secret = make_event(bob, status="private", name="Bob Secret Day")
    token = new_token(alice)
    r = client.get(f"/api/v1/events/{public['id']}", headers=auth(token))
    assert r.status_code == 200 and r.json()["name"] == "International Chess Day"
    r = client.get(f"/api/v1/events/{secret['id']}", headers=auth(token))
    assert r.status_code == 404 and r.json() == {"error": "No such event."}


def test_tokens_never_act_as_admin(client):
    admin = make_user("root@example.social", admin=True)
    bob = make_user("bob@example.social")
    secret = make_event(bob, status="private", name="Bob Secret Day")
    token = new_token(admin, trust="trusted")
    assert client.get(f"/api/v1/events/{secret['id']}", headers=auth(token)).status_code == 404


def test_calendars_and_their_events(client):
    alice, bob = make_user(), make_user("bob@example.social")
    e1 = make_event()
    e2 = make_event(name="Pizza Day", month=2, day=9)
    mine = make_calendar(alice, "Alice Private", "private", [e1, e2])
    theirs = make_calendar(bob, "Bob Private", "private", [e1])
    token = new_token(alice)

    r = client.get("/api/v1/calendars", params={"mine": "true"}, headers=auth(token))
    assert [c["title"] for c in r.json()["calendars"]] == ["Alice Private"]
    assert r.json()["calendars"][0]["visibility"] == "private"

    r = client.get(f"/api/v1/calendars/{mine['id']}/events", headers=auth(token))
    body = r.json()
    assert body["total"] == 2 and [e["name"] for e in body["events"]] == [
        "Pizza Day",
        "International Chess Day",
    ]
    r = client.get(
        f"/api/v1/calendars/{mine['id']}/events",
        params={"month": 7, "limit": 1},
        headers=auth(token),
    )
    assert r.json()["total"] == 1 and len(r.json()["events"]) == 1

    r = client.get(f"/api/v1/calendars/{theirs['id']}/events", headers=auth(token))
    assert r.status_code == 404


def test_api_needs_no_csrf(client):
    token = new_token(make_user())
    assert client.delete("/api/v1/events", headers=auth(token)).status_code == 405
    assert client.post("/api/v1/events", json={}, headers=auth(token)).status_code == 400


# ------------------------------------------------------------------ MCP


class MCP:
    """A tiny Streamable HTTP client: JSON responses, one session."""

    def __init__(self, client, token: str):
        self.client = client
        self.headers = {
            **auth(token),
            "accept": "application/json, text/event-stream",
            "content-type": "application/json",
        }
        self.ids = 0

    def post(self, method: str, params: dict | None = None, notify: bool = False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            self.ids += 1
            msg["id"] = self.ids
        return self.client.post("/mcp", headers=self.headers, content=json.dumps(msg))

    def start(self) -> dict:
        r = self.post(
            "initialize",
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1"},
            },
        )
        assert r.status_code == 200, r.text
        if sid := r.headers.get("mcp-session-id"):
            self.headers["mcp-session-id"] = sid
        self.headers["mcp-protocol-version"] = PROTOCOL
        self.post("notifications/initialized", notify=True)
        return r.json()["result"]

    def call(self, name: str, **arguments) -> dict:
        r = self.post("tools/call", {"name": name, "arguments": arguments})
        assert r.status_code == 200, r.text
        return r.json()["result"]


def test_mcp_lists_the_read_tools(client):
    mcp = MCP(client, new_token(make_user()))
    info = mcp.start()
    assert info["serverInfo"]["name"] == "celebratetoday.app"
    tools = {t["name"]: t for t in mcp.post("tools/list").json()["result"]["tools"]}
    assert set(tools) == {
        "whoami",
        "search_events",
        "get_event",
        "list_calendars",
        "list_calendar_events",
        "propose_translation",
        "propose_event",
        "list_my_proposals",
    }
    assert tools["search_events"]["annotations"]["readOnlyHint"] is True
    assert tools["propose_event"]["annotations"].get("readOnlyHint") is not True
    assert "public library" in tools["search_events"]["description"]
    assert tools["get_event"]["inputSchema"]["required"] == ["event_id"]


def test_mcp_tool_calls_read_as_the_token_owner(client):
    alice, bob = make_user(), make_user("bob@example.social")
    public = make_event()
    secret = make_event(bob, status="private", name="Bob Secret Day")
    mcp = MCP(client, new_token(alice))
    mcp.start()
    assert mcp.call("whoami")["structuredContent"]["acct"] == alice["acct"]
    found = mcp.call("search_events", q="chess")["structuredContent"]
    assert [e["id"] for e in found["events"]] == [public["id"]]
    assert mcp.call("get_event", event_id=public["id"])["isError"] is False
    assert mcp.call("get_event", event_id=secret["id"])["isError"] is True


def test_mcp_needs_a_token(client):
    r = client.post(
        "/mcp",
        headers={
            "accept": "application/json, text/event-stream",
            "content-type": "application/json",
        },
        content=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
        follow_redirects=False,
    )
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"
    assert "token" in r.json()["error"]


def test_mcp_tool_call_counts_once_against_the_rate_limit(client):
    admin = make_user("root@example.social", admin=True)
    mcp = MCP(client, new_token(admin, rate_limit=4))
    mcp.start()  # initialize + initialized: 2 requests
    assert mcp.call("whoami")["isError"] is False  # 3
    assert mcp.call("whoami")["isError"] is False  # 4
    assert mcp.post("tools/list").status_code == 429  # 5


# ------------------------------------------------------------------ proposals


def test_propose_translation_waits_in_the_admin_queue(client):
    e = make_event(description="The day FIDE was founded.")
    alice = make_user()
    token = new_token(alice)
    r = client.post(
        "/api/v1/translations",
        json={"kind": "event", "id": e["id"], "lang": "lt", "name": "Šachmatų diena"},
        headers=auth(token),
    )
    assert r.status_code == 201, r.text
    [t] = r.json()["translations"]
    assert (t["field"], t["lang"], t["status"]) == ("name", "lt", "proposed")
    with db.read() as conn:
        row = conn.execute("SELECT * FROM translations WHERE id = ?", (t["id"],)).fetchone()
        admin = make_user("root@example.social", admin=True)
        queue = services.translation_queue(conn, admin, as_admin=True)
    assert row["token_id"] and row["author_id"] == alice["id"] and row["origin"] == "api"
    assert [q["id"] for q in queue] == [t["id"]]
    mine = client.get("/api/v1/translations/mine", headers=auth(token)).json()
    assert [m["id"] for m in mine["translations"]] == [t["id"]]

    # the same text again, a wrong field, an unknown language: 400 with a reason
    for body in (
        {"kind": "event", "id": e["id"], "lang": "lt", "name": "Šachmatų diena"},
        {"kind": "event", "id": e["id"], "lang": "lt", "title": "x"},
        {"kind": "event", "id": e["id"], "lang": "xx", "name": "x"},
    ):
        r = client.post("/api/v1/translations", json=body, headers=auth(token))
        assert r.status_code == 400 and r.json()["error"], body


def test_trusted_tokens_and_owners_approve_at_once(client):
    e = make_event()
    admin = make_user("root@example.social", admin=True)
    trusted = new_token(admin, trust="trusted")
    r = client.post(
        "/api/v1/translations",
        json={"kind": "event", "id": e["id"], "lang": "th", "name": "วันหมากรุก"},
        headers=auth(trusted),
    )
    assert r.json()["translations"][0]["status"] == "approved"
    got = client.get(f"/api/v1/events/{e['id']}", headers=auth(trusted)).json()
    assert got["translations"]["th"]["name"] == {"text": "วันหมากรุก", "status": "approved"}

    standard = new_token(admin)  # an admin's standard token waits like anyone's
    r = client.post(
        "/api/v1/translations",
        json={"kind": "event", "id": e["id"], "lang": "lt", "name": "Šachmatų diena"},
        headers=auth(standard),
    )
    assert r.json()["translations"][0]["status"] == "proposed"

    alice = make_user()
    cal = make_calendar(alice, "Alice Days", "private", [e])
    r = client.post(
        "/api/v1/translations",
        json={"kind": "calendar", "id": cal["id"], "lang": "lt", "title": "Alisos dienos"},
        headers=auth(new_token(alice)),
    )
    assert r.json()["translations"][0]["status"] == "approved"  # her own calendar


def test_cannot_propose_on_what_the_token_cannot_see(client):
    bob = make_user("bob@example.social")
    secret = make_event(bob, status="private", name="Bob Secret Day")
    r = client.post(
        "/api/v1/translations",
        json={"kind": "event", "id": secret["id"], "lang": "lt", "name": "x"},
        headers=auth(new_token(make_user())),
    )
    assert r.status_code == 400 and "No such event" in r.json()["error"]


def test_missing_lists_what_still_needs_a_language(client):
    alice = make_user()
    e1, e2 = make_event(), make_event(name="Pizza Day", month=2, day=9)
    cal = make_calendar(alice, "Mine", "private", [e1, e2])
    token = new_token(make_user("root@example.social", admin=True), trust="trusted")
    client.post(
        "/api/v1/translations",
        json={"kind": "event", "id": e1["id"], "lang": "lt", "name": "Šachmatų diena"},
        headers=auth(token),
    )
    r = client.get(
        f"/api/v1/calendars/{cal['id']}/events",
        params={"missing": "lt"},
        headers=auth(new_token(alice)),
    )
    assert [e["name"] for e in r.json()["events"]] == ["Pizza Day"]
    r = client.get(
        f"/api/v1/calendars/{cal['id']}/events",
        params={"missing": "klingon"},
        headers=auth(new_token(alice)),
    )
    assert r.status_code == 400


def test_propose_event_goes_to_review_or_straight_in_when_trusted(client):
    alice = make_user()
    body = {"name": "World Pebble Day", "emoji": "⌚", "month": 4, "day": 11, "tags": "tech"}
    r = client.post("/api/v1/events", json=body, headers=auth(new_token(alice)))
    assert r.status_code == 201, r.text
    e = r.json()
    assert (e["status"], e["owner"], e["tags"]) == ("pending", alice["acct"], ["tech"])
    with db.read() as conn:
        assert [q["id"] for q in services.review_queue(conn)] == [e["id"]]
    r = client.post("/api/v1/events", json=body, headers=auth(new_token(alice)))
    assert r.status_code == 400  # same name on the same day

    admin = make_user("root@example.social", admin=True)
    r = client.post(
        "/api/v1/events",
        json={**body, "name": "World Watch Day"},
        headers=auth(new_token(admin, trust="trusted")),
    )
    assert r.json()["status"] == "public"
    r = client.post(
        "/api/v1/events",
        json={**body, "name": "Flag Day", "emoji": "🇱🇹"},
        headers=auth(new_token(alice)),
    )
    assert r.status_code == 400 and "emoji" in r.json()["error"].lower()


def test_mcp_propose_tools(client):
    e = make_event()
    mcp = MCP(client, new_token(make_user()))
    mcp.start()
    res = mcp.call(
        "propose_translation", data={"kind": "event", "id": e["id"], "lang": "lt", "name": "Diena"}
    )
    assert res["isError"] is False
    assert res["structuredContent"]["translations"][0]["status"] == "proposed"
    res = mcp.call("propose_translation", data={"kind": "event", "id": e["id"], "lang": "zz"})
    assert res["isError"] is True
    listed = mcp.call("list_my_proposals")["structuredContent"]["translations"]
    assert len(listed) == 1
