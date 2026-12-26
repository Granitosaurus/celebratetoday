"""JSON API: likes, the calendar export a watch (or anything else) loads, and today for a
phone widget."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from litestar import Request, Response, Router, delete, get, post
from litestar.di import NamedDependency
from litestar.enums import RequestEncodingType
from litestar.exceptions import NotFoundException
from litestar.params import Body, FromPath, FromQuery, QueryParameter

from .. import dates, db, i18n, services
from ..config import settings
from ..web import clippings_name, require_login, write_rate_limit

Form = Annotated[dict[str, str], Body(media_type=RequestEncodingType.URL_ENCODED)]


def err(message: str, status: int = 400) -> Response:
    return Response({"error": message}, status_code=status)


def _like_event(user: dict, event_id: int, liked: bool) -> Response:
    try:
        with db.connect() as conn:
            e = services.set_event_like(conn, user, event_id, liked)
    except services.InputError as exc:
        return err(str(exc), 404)
    return Response({"liked": liked, "count": e["likes"]})


def _clip_event(
    request: Request, user: dict, event_id: int, on: bool, calendar: int | None
) -> Response:
    """Clip an event into one of the person's calendars, or take it out. `calendar` (an id, 0 for
    Clippings) defaults to the one last clipped into. Answers with that calendar, which the toast
    names, and `in`: every calendar of theirs that now holds the event."""
    try:
        with db.connect() as conn:
            c = services.set_clip(
                conn, user, event_id, on, calendar, **clippings_name(request, user)
            )
            now_in = services.clipped_events(conn, user, [event_id]).get(event_id, [])
    except services.InputError as exc:
        return err(str(exc), 404 if str(exc).startswith("No such") else 400)
    shown = c and {
        "id": services.clip_id(c), "title": c["title"], "url": services.calendar_url(c)
    }  # fmt: skip
    return Response({"in": now_in, "calendar": shown})


@post(
    "/api/events/{event_id:int}/clip", sync_to_thread=True, guards=[require_login], status_code=200
)
def event_clip(
    request: Request,
    user: NamedDependency[dict | None],
    event_id: FromPath[int],
    calendar: FromQuery[int | None] = None,
) -> Response:
    return _clip_event(request, user, event_id, True, calendar)


@delete(
    "/api/events/{event_id:int}/clip", sync_to_thread=True, guards=[require_login], status_code=200
)
def event_unclip(
    request: Request,
    user: NamedDependency[dict | None],
    event_id: FromPath[int],
    calendar: FromQuery[int | None] = None,
) -> Response:
    return _clip_event(request, user, event_id, False, calendar)


def _like_calendar(user: dict, calendar_id: int, liked: bool) -> Response:
    try:
        with db.connect() as conn:
            c = services.set_calendar_like(conn, user, calendar_id, liked)
    except services.InputError as exc:
        return err(str(exc), 404)
    return Response({"liked": liked, "count": c["likes"]})


def _follow_calendar(user: dict, calendar_id: int, on: bool) -> Response:
    """Follow a calendar (its events show on My today), or stop."""
    try:
        with db.connect() as conn:
            services.set_subscription(conn, user, calendar_id, on)
    except services.InputError as exc:
        return err(str(exc), 404 if str(exc) == "No such calendar." else 400)
    return Response({"following": on})


@post(
    "/api/calendars/{calendar_id:int}/follow",
    sync_to_thread=True,
    guards=[require_login],
    status_code=200,
)
def calendar_follow(user: NamedDependency[dict | None], calendar_id: FromPath[int]) -> Response:
    return _follow_calendar(user, calendar_id, True)


@delete(
    "/api/calendars/{calendar_id:int}/follow",
    sync_to_thread=True,
    guards=[require_login],
    status_code=200,
)
def calendar_unfollow(user: NamedDependency[dict | None], calendar_id: FromPath[int]) -> Response:
    return _follow_calendar(user, calendar_id, False)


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


def _anonymous_cache(request: Request) -> str:
    """Cache policy for JSON anyone may see. Only an answer whose language is in the URL may sit
    in a shared cache: otherwise it depends on Accept-Language or a cookie, and Cloudflare
    ignores `Vary` for those."""
    scope = "public" if i18n.explicit_lang(request) else "private"
    return f"{scope}, max-age=300"


@get("/api/calendars/{calendar_id:int}/export.json", sync_to_thread=True)
def calendar_export(
    request: Request,
    user: NamedDependency[dict | None],
    calendar_id: FromPath[int],
    year: FromQuery[int | None] = None,
    full: FromQuery[int] = 0,
) -> Response:
    """The calendar as JSON for a watch. Anyone who can see the calendar can fetch it;
    private calendars answer 404 unless the owner is logged in. `lang` (e.g. `lt`) gives
    names and descriptions in that language where translated; unsupported values are
    ignored (English)."""
    bearer = request.headers.get("authorization", "")
    with db.read() as conn:
        if bearer.lower().startswith("bearer "):
            # a linked watch's phone: it may read its owner's calendars, private ones included
            user = services.user_for_watch_token(conn, bearer[7:].strip())
            if user is None:
                return err("Unknown or revoked token.", 401)
        c = services.get_calendar(conn, calendar_id)
        if not services.can_view_calendar(c, user):
            raise NotFoundException()
        payload = services.export_payload(
            conn, c, year=year, full=bool(full), lang=i18n.request_lang(request, user)
        )
    if user and user.get("link_id"):
        with db.connect() as conn:
            services.touch_watch_link(conn, user["link_id"])
    payload.pop("generated")  # keeps the body (and so the ETag) stable until the data changes
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    etag = '"' + hashlib.sha256(body.encode()).hexdigest()[:20] + '"'
    shared = bool(c["is_public"]) and not c["hidden"] and not (user and user.get("link_id"))
    headers = {
        "etag": etag,
        "cache-control": _anonymous_cache(request) if shared else "private, no-store",
        "access-control-allow-origin": "*" if shared else "null",
    }
    if i18n.explicit_lang(request) is None:
        headers["vary"] = "Accept-Language, Cookie"  # the language came from the request
    if request.headers.get("if-none-match") == etag:
        return Response(None, status_code=304, headers=headers)
    return Response(body, media_type="application/json", headers=headers)


# ------------------------------------------------------------ today, for a widget


DATE_ERROR = "date must be YYYY-MM-DD or MM-DD."


def _today_date(date_: str, tz: str) -> date | str:
    """The day to show: `date` (YYYY-MM-DD, or MM-DD in `tz`'s current year) wins, then
    today in `tz`, then today in UTC. Returns an error message when either is malformed."""
    if tz:
        try:
            now = datetime.now(ZoneInfo(tz)).date()
        except (ZoneInfoNotFoundError, ValueError):
            return "Unknown time zone."
    else:
        now = dates.today()
    if not date_:
        return now
    md = dates.parse_key(date_)
    if md:
        if md == (2, 29) and not dates.is_leap(now.year):
            return DATE_ERROR
        return date(now.year, *md)
    if len(date_) != 10:
        return DATE_ERROR
    try:
        return date.fromisoformat(date_)
    except ValueError:
        return DATE_ERROR


def _today_response(
    request: Request, user: dict | None, calendars: str, date_: str, tz: str
) -> Response:
    """/today.json (user None: public calendars, Official by default, cacheable) and
    /mytoday.json (the user's subscriptions by default, private, no-store). Both take
    `?lang=` (translated names and descriptions, falling back to the source text); an
    unsupported language is not an error, the answer is in English with `"lang": "en"`."""
    day = _today_date(date_.strip()[:10], tz.strip()[:64])
    if isinstance(day, str):
        return err(day)
    try:
        ids = [int(x) for x in calendars.split(",") if x.strip()] if calendars else []
    except ValueError:
        return err("calendars must be a comma-separated list of ids.")
    ids = list(dict.fromkeys(ids))
    if len(ids) > services.TODAY_MAX_CALENDARS:
        return err(f"At most {services.TODAY_MAX_CALENDARS} calendars.")

    def visible(c: dict | None) -> bool:
        if user:
            return services.can_subscribe_calendar(c, user)
        return services.can_view_calendar(c, None)

    with db.read() as conn:
        if ids:
            found = [(i, services.get_calendar(conn, i)) for i in ids]
        elif user:
            found = [(c["id"], c) for c in services.subscribed_calendars(conn, user)]
        else:
            intl = services.international_calendar(conn)
            found = [(intl["id"], intl)] if intl else []
        shown = [c for _, c in found if visible(c)]
        missing = [i for i, c in found if not visible(c)]
        payload = services.today_payload(conn, shown, day, i18n.request_lang(request, user))
    if user and user.get("link_id"):
        with db.connect() as conn:
            services.touch_watch_link(conn, user["link_id"])
    if missing:
        payload["missing"] = missing
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    etag = '"' + hashlib.sha256(body.encode()).hexdigest()[:20] + '"'
    headers = {"etag": etag}
    if user:
        headers |= {"cache-control": "private, no-store", "access-control-allow-origin": "null"}
    else:
        headers |= {
            "cache-control": _anonymous_cache(request),
            "access-control-allow-origin": "*",
        }
    if i18n.explicit_lang(request) is None:
        headers["vary"] = "Accept-Language, Cookie"  # the language came from the request
    if request.headers.get("if-none-match") == etag:
        return Response(None, status_code=304, headers=headers)
    return Response(body, media_type="application/json", headers=headers)


@get("/today.json", sync_to_thread=True)
def today_json(
    request: Request,
    calendars: FromQuery[str] = "",
    date_: Annotated[str, QueryParameter(name="date")] = "",
    tz: FromQuery[str] = "",
) -> Response:
    """Today's events in some public calendars, for a phone widget. `calendars` is a comma
    list of ids (default: Official); ones that are gone or private are listed in `missing`
    instead of failing the whole widget. Anonymous on purpose, so the answer is cacheable."""
    return _today_response(request, None, calendars, date_, tz)


@get("/mytoday.json", sync_to_thread=True)
def mytoday_json(
    request: Request,
    user: NamedDependency[dict | None],
    calendars: FromQuery[str] = "",
    date_: Annotated[str, QueryParameter(name="date")] = "",
    tz: FromQuery[str] = "",
) -> Response:
    """Today in the calendars a person subscribed to (`/mytoday`), their private ones too.
    A linked phone (widget or watch) sends `Authorization: Bearer <token>`; a browser uses
    its login. `calendars` picks others instead: any they could subscribe to."""
    bearer = request.headers.get("authorization", "")
    if bearer.lower().startswith("bearer "):
        with db.read() as conn:
            user = services.user_for_watch_token(conn, bearer[7:].strip())
        if user is None:
            return err("Unknown or revoked token.", 401)
    if user is None:
        return err("Log in, or link this device first.", 401)
    return _today_response(request, user, calendars, date_, tz)


# ------------------------------------------------------- the Pebble settings page
# The page is bundled in the watchapp, so its origin is "null" and it calls these with
# plain GET/POST (no custom headers, so no preflight). They are in the CSRF exclude list.

CORS = {"access-control-allow-origin": "*", "cache-control": "no-store"}


def _cors(body: dict | list, status: int = 200) -> Response:
    return Response(body, status_code=status, headers=CORS)


def _calendar_row(c: dict, visibility: str | None = None) -> dict:
    row = {"id": c["id"], "name": c["title"], "emoji": c["emoji"], "events": c["event_count"]}
    if c["owner_acct"]:
        row["by"] = c["owner_name"] or c["owner_acct"]
    if visibility:
        row["visibility"] = visibility
    return row


@get("/api/pebble/calendars", sync_to_thread=True)
def pebble_directory(q: FromQuery[str] = "") -> Response:
    """The listed calendars, for the settings page's picker (search matches the title)."""
    with db.read() as conn:
        rows = services.listed_calendars(conn, limit=100, q=q[:60])
    return _cors([_calendar_row(c) for c in rows])


@post("/api/pebble/link", sync_to_thread=True, status_code=200, middleware=write_rate_limit)
def pebble_link_start(device: FromQuery[str] = "watch") -> Response:
    """Start linking a device (`?device=watch`, the default, or `android`)."""
    with db.connect() as conn:
        link = services.start_watch_link(conn, device)
    link["url"] = settings.url("/pebble/link?code=" + link["code"])
    return _cors(link)


@get("/api/pebble/link/{code:str}", sync_to_thread=True)
def pebble_link_status(code: FromPath[str]) -> Response:
    with db.read() as conn:
        return _cors({"status": services.watch_link_status(conn, code)})


@post("/api/pebble/me", sync_to_thread=True, status_code=200, middleware=write_rate_limit)
def pebble_me(data: Form) -> Response:
    """Who a token belongs to and that person's calendars (private ones included)."""
    with db.read() as conn:
        user = services.user_for_watch_token(conn, data.get("token", ""))
        if user is None:
            return _cors({"error": "Unknown or revoked token."}, 401)
        rows = services.user_calendars(conn, user["id"])
    return _cors(
        {
            "acct": user["acct"],
            "calendars": [
                _calendar_row(c, "public" if c["is_public"] else "private") for c in rows
            ],
        }
    )


router = Router(
    path="/",
    route_handlers=[
        event_clip,
        event_unclip,
        event_like,
        event_unlike,
        calendar_like,
        calendar_unlike,
        calendar_follow,
        calendar_unfollow,
        calendar_export,
        today_json,
        mytoday_json,
        pebble_directory,
        pebble_link_start,
        pebble_link_status,
        pebble_me,
    ],
)
