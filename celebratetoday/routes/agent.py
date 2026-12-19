"""Read API for scripts and AI agents, authenticated with a personal access token.

Every route here is also an MCP tool: `mcp_tool=...` on the decorator is all litestar-mcp
needs (see `celebratetoday/mcp.py`). A tool call runs the route through Litestar's normal
pipeline, so `require_token` guards the MCP tools exactly as it guards plain HTTP calls.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from litestar import Request, Response, Router, get
from litestar.connection import ASGIConnection
from litestar.exceptions import (
    HTTPException,
    NotAuthorizedException,
    NotFoundException,
    TooManyRequestsException,
)
from litestar.handlers.base import BaseRouteHandler
from litestar.params import FromPath, FromQuery

from .. import db, services
from ..config import settings

STATE_KEY = "token_user"
SEARCH_MAX = 100
CALENDAR_PAGE_MAX = 500


class TokenRateLimiter:
    """Requests per minute per token, in memory. The app always runs one worker (`ct serve`),
    so one process sees every request; a restart forgets the counts, which is fine."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._windows: dict[int, tuple[int, int]] = {}

    def hit(self, token_id: int, limit: int) -> bool:
        """Count one request; False once the token is over `limit` in this minute."""
        minute = int(time.time() // 60)
        with self._lock:
            start, count = self._windows.get(token_id, (minute, 0))
            if start != minute:
                start, count = minute, 0
            count += 1
            self._windows[token_id] = (start, count)
            if len(self._windows) > 10_000:  # drop stale windows now and then
                self._windows = {k: v for k, v in self._windows.items() if v[0] == minute}
            return count <= limit

    def reset(self) -> None:
        with self._lock:
            self._windows.clear()


limiter = TokenRateLimiter()


def _bearer(connection: ASGIConnection) -> str:
    header = connection.headers.get("authorization", "")
    return header[7:].strip() if header.lower().startswith("bearer ") else ""


def require_token(connection: ASGIConnection, _: BaseRouteHandler | None = None) -> None:
    """Guard: a valid personal access token, within its rate limit. Puts the token's viewer in
    `connection.state` for the handler. On /mcp it runs once for the JSON-RPC request; the tool
    call it dispatches inherits that state, so one tool call counts once."""
    if connection.scope.get("state", {}).get(STATE_KEY):
        return
    token = _bearer(connection)
    if not token:
        raise NotAuthorizedException("Send a personal access token: Authorization: Bearer ctp_...")
    with db.read() as conn:
        viewer = services.user_for_access_token(conn, token)
    if viewer is None:
        raise NotAuthorizedException("Unknown or revoked token.")
    if not limiter.hit(viewer["token_id"], viewer["rate_limit"]):
        raise TooManyRequestsException(
            f"Rate limit: {viewer['rate_limit']} requests a minute for this token."
        )
    if services.access_token_needs_touch(viewer):
        with db.connect() as conn:
            services.touch_access_token(conn, viewer["token_id"])
    connection.scope.setdefault("state", {})[STATE_KEY] = viewer


def json_error(request: Request, exc: HTTPException) -> Response:
    """JSON errors here, instead of the app's HTML pages and login redirect."""
    headers = {"www-authenticate": "Bearer"} if exc.status_code == 401 else None
    return Response({"error": exc.detail}, status_code=exc.status_code, headers=headers)


def _viewer(request: Request) -> dict:
    return request.scope["state"][STATE_KEY]


def tool(path: str, name: str) -> Callable:
    """A read-only GET route that is also the MCP tool `name`. The docstring becomes the
    route's `description`, which is what litestar-mcp shows agents (the function itself is
    wrapped by `sync_to_thread`, which hides its docstring)."""

    def decorate(fn: Callable) -> Callable:
        return get(
            path,
            sync_to_thread=True,
            description=" ".join((fn.__doc__ or "").split()),
            mcp_tool=name,
            mcp_read_only=True,
        )(fn)

    return decorate


def _event(e: dict) -> dict:
    out = services.event_json(e)
    out["owner"] = e.get("owner_acct")
    out["page"] = settings.url(services.event_url(e))
    return out


def _calendar(c: dict) -> dict:
    return {
        "id": c["id"],
        "title": c["title"],
        "blurb": c["blurb"],
        "emoji": c["emoji"],
        "owner": c["owner_acct"],
        "visibility": services.calendar_visibility(c),
        "events": c["event_count"],
        "page": settings.url(services.calendar_url(c)),
    }


@tool("/me", "whoami")
def whoami(request: Request) -> dict:
    """Who this access token belongs to, and its trust level and rate limit (requests a
    minute). Standard tokens' proposals wait for review; trusted ones are an admin's."""
    v = _viewer(request)
    return {
        "acct": v["acct"],
        "token": {"name": v["token_name"], "trust": v["trust"], "rate_limit": v["rate_limit"]},
    }


@tool("/events", "search_events")
def search_events(
    request: Request,
    q: FromQuery[str] = "",
    month: FromQuery[int] = 0,
    day: FromQuery[int] = 0,
    tag: FromQuery[str] = "",
    country: FromQuery[str] = "",
    limit: FromQuery[int] = 20,
    offset: FromQuery[int] = 0,
) -> dict:
    """Search events (named observances on a day of the year, each with one emoji): the public
    library plus the token owner's own. `q` matches name, tags and description; `month` and
    `day` pick a date; `country` is an ISO 3166-1 alpha-2 code or WW for worldwide. Most liked
    first. Returns `total` and one page of events (`limit` up to 100)."""
    limit = max(1, min(limit, SEARCH_MAX))
    with db.read() as conn:
        rows, total = services.list_events(
            conn,
            _viewer(request),
            q=q,
            tag=tag.strip().lower(),
            scope=country.strip().upper(),
            month=month,
            day=day,
            limit=limit,
            offset=max(0, offset),
        )
    return {"total": total, "offset": max(0, offset), "events": [_event(e) for e in rows]}


@tool("/events/{event_id:int}", "get_event")
def get_event(request: Request, event_id: FromPath[int]) -> dict:
    """One event by id with all its fields: name, emoji, month, day, year (null = every year),
    scope (country or WW), tags, description, source url, status and likes."""
    with db.read() as conn:
        e = services.get_event(conn, event_id)
        if not services.can_view_event(conn, e, _viewer(request)):
            raise NotFoundException("No such event.")
    return _event(e)


@tool("/calendars", "list_calendars")
def list_calendars(request: Request, q: FromQuery[str] = "", mine: FromQuery[bool] = False) -> dict:
    """Calendars to look into: the Official one and the listed public calendars (`q` matches
    the title), or with `mine` the token owner's own, private ones included."""
    viewer = _viewer(request)
    with db.read() as conn:
        if mine:
            rows = services.user_calendars(conn, viewer["id"])
        else:
            rows = services.listed_calendars(conn, limit=100, q=q[:60])
            official = services.official_calendar(conn)
            if official and q.strip().lower() in official["title"].lower():
                rows = [official, *rows]
    return {"calendars": [_calendar(c) for c in rows]}


@tool("/calendars/{calendar_id:int}/events", "list_calendar_events")
def list_calendar_events(
    request: Request,
    calendar_id: FromPath[int],
    month: FromQuery[int] = 0,
    limit: FromQuery[int] = 200,
    offset: FromQuery[int] = 0,
) -> dict:
    """The events in one calendar in date order, with the calendar's emoji for each. Big
    calendars come in pages (`limit` up to 500, `offset`); `month` keeps one month."""
    viewer = _viewer(request)
    limit = max(1, min(limit, CALENDAR_PAGE_MAX))
    offset = max(0, offset)
    with db.read() as conn:
        c = services.get_calendar(conn, calendar_id)
        if not services.can_view_calendar(c, viewer):
            raise NotFoundException("No such calendar.")
        rows = [
            e
            for e in services.calendar_events(conn, calendar_id)
            if (e["owner_id"] == viewer["id"] or not (e["hidden"] or e["owner_banned"]))
            and (not 1 <= month <= 12 or e["month"] == month)
        ]
    page = []
    for e in rows[offset : offset + limit]:
        item = _event(e)
        item["emoji"] = e["shown_emoji"]
        page.append(item)
    return {"calendar": _calendar(c), "total": len(rows), "offset": offset, "events": page}


router = Router(
    path="/api/v1",
    route_handlers=[whoami, search_events, get_event, list_calendars, list_calendar_events],
    guards=[require_token],
    exception_handlers={HTTPException: json_error},
)
