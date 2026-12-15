"""JSON API: likes, and the calendar export a watch (or anything else) loads."""

from __future__ import annotations

import hashlib
import json

from litestar import Request, Response, Router, delete, get, post
from litestar.di import NamedDependency
from litestar.exceptions import NotFoundException
from litestar.params import FromPath, FromQuery

from .. import db, services
from ..web import require_login


def err(message: str, status: int = 400) -> Response:
    return Response({"error": message}, status_code=status)


def _like_event(user: dict, event_id: int, liked: bool) -> Response:
    try:
        with db.connect() as conn:
            e = services.set_event_like(conn, user, event_id, liked)
    except services.InputError as exc:
        return err(str(exc), 404)
    return Response({"liked": liked, "count": e["likes"]})


def _like_calendar(user: dict, calendar_id: int, liked: bool) -> Response:
    try:
        with db.connect() as conn:
            c = services.set_calendar_like(conn, user, calendar_id, liked)
    except services.InputError as exc:
        return err(str(exc), 404)
    return Response({"liked": liked, "count": c["likes"]})


@post(
    "/api/events/{event_id:int}/like", sync_to_thread=True, guards=[require_login], status_code=200
)
def event_like(user: NamedDependency[dict | None], event_id: FromPath[int]) -> Response:
    return _like_event(user, event_id, True)


@delete(
    "/api/events/{event_id:int}/like", sync_to_thread=True, guards=[require_login], status_code=200
)
def event_unlike(user: NamedDependency[dict | None], event_id: FromPath[int]) -> Response:
    return _like_event(user, event_id, False)


@post(
    "/api/calendars/{calendar_id:int}/like",
    sync_to_thread=True,
    guards=[require_login],
    status_code=200,
)
def calendar_like(user: NamedDependency[dict | None], calendar_id: FromPath[int]) -> Response:
    return _like_calendar(user, calendar_id, True)


@delete(
    "/api/calendars/{calendar_id:int}/like",
    sync_to_thread=True,
    guards=[require_login],
    status_code=200,
)
def calendar_unlike(user: NamedDependency[dict | None], calendar_id: FromPath[int]) -> Response:
    return _like_calendar(user, calendar_id, False)


@get("/api/calendars/{calendar_id:int}/export.json", sync_to_thread=True)
def calendar_export(
    request: Request,
    user: NamedDependency[dict | None],
    calendar_id: FromPath[int],
    year: FromQuery[int | None] = None,
    full: FromQuery[int] = 0,
) -> Response:
    """The calendar as JSON for a watch. Anyone who can see the calendar can fetch it;
    private calendars answer 404 unless the owner is logged in."""
    with db.read() as conn:
        c = services.get_calendar(conn, calendar_id)
        if not services.can_view_calendar(c, user):
            raise NotFoundException()
        payload = services.export_payload(conn, c, year=year, full=bool(full))
    payload.pop("generated")  # keeps the body (and so the ETag) stable until the data changes
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    etag = '"' + hashlib.sha256(body.encode()).hexdigest()[:20] + '"'
    shared = bool(c["is_public"]) and not c["hidden"]
    headers = {
        "etag": etag,
        "cache-control": "public, max-age=300" if shared else "private, no-store",
        "access-control-allow-origin": "*" if shared else "null",
    }
    if request.headers.get("if-none-match") == etag:
        return Response(None, status_code=304, headers=headers)
    return Response(body, media_type="application/json", headers=headers)


router = Router(
    path="/",
    route_handlers=[
        event_like,
        event_unlike,
        calendar_like,
        calendar_unlike,
        calendar_export,
    ],
)
