"""The share cards' pictures (og:image), see `cards.py`.

Crawlers fetch these without a session, so they show what anyone may see and take their language
from the URL only (`/lt/card/...`). That makes them the same for everybody and cacheable.
"""

from __future__ import annotations

from litestar import Request, Response, Router, get
from litestar.exceptions import NotFoundException
from litestar.params import FromPath

from .. import cards, dates, db, i18n, services
from ..config import SOURCE_LANG


def _lang(request: Request) -> str:
    return i18n.explicit_lang(request) or SOURCE_LANG


def _name(file: str) -> str:
    name, dot, ext = file.rpartition(".")
    if not dot or ext != "jpg":
        raise NotFoundException()
    return name


def _picture(card: cards.Card) -> Response[bytes]:
    return Response(
        cards.render(card),
        media_type="image/jpeg",
        # An hour, not longer: a card can show a user's event, and one that is taken down or made
        # private must leave Cloudflare's cache without a purge.
        headers={"cache-control": "public, max-age=3600"},
    )


@get("/site.jpg", sync_to_thread=True)
def site_card() -> Response[bytes]:
    return _picture(cards.site())


@get("/event/{file:str}", sync_to_thread=True)
def event_card(request: Request, file: FromPath[str]) -> Response[bytes]:
    lang = _lang(request)
    with db.read() as conn:
        e = services.get_event_by_slug(conn, _name(file))
        if not services.can_view_event(conn, e, None):
            raise NotFoundException()
        e = services.next_date(conn, e)
        plain = cards.for_event(e)
        services.translate_events(conn, [e], lang)
    return _picture(cards.best(cards.for_event(e, lang), plain))


@get("/day/{file:str}", sync_to_thread=True)
def day_card(request: Request, file: FromPath[str]) -> Response[bytes]:
    md = dates.parse_key(_name(file))
    if not md:
        raise NotFoundException()
    lang = _lang(request)
    with db.read() as conn:
        events = services.day_events(conn, None, *md, dates.today().year)
        named = services.event_calendars(conn, [e["id"] for e in events], SOURCE_LANG)
        stories = services.group_day(events, named)["stories"] or events
        plain = cards.for_day(*md, stories)
        services.translate_events(conn, stories, lang)
    return _picture(cards.best(cards.for_day(*md, stories, lang), plain))


@get("/month/{file:str}", sync_to_thread=True)
def month_card(request: Request, file: FromPath[str]) -> Response[bytes]:
    name = _name(file)
    if name not in {str(n) for n in range(1, 13)}:
        raise NotFoundException()
    month, lang = int(name), _lang(request)
    with db.read() as conn:
        by_day = services.month_stories(conn, month, dates.today().year)
        plain = cards.for_month(month, by_day)
        services.translate_events(conn, [day[0] for day in by_day.values()], lang)
    return _picture(cards.best(cards.for_month(month, by_day, lang), plain))


def _calendar(request: Request, acct: str | None, slug: str) -> Response[bytes]:
    lang = _lang(request)
    with db.read() as conn:
        c = services.get_calendar_by_path(conn, acct, slug)
        if not services.can_view_calendar(c, None):
            raise NotFoundException()
        plain = cards.for_calendar(c)
        services.translate_calendars(conn, [c], lang)
    return _picture(cards.best(cards.for_calendar(c, lang), plain))


@get("/calendar/{file:str}", sync_to_thread=True)
def site_calendar_card(request: Request, file: FromPath[str]) -> Response[bytes]:
    return _calendar(request, None, _name(file))


@get("/user/{acct:str}/calendar/{file:str}", sync_to_thread=True)
def user_calendar_card(
    request: Request, acct: FromPath[str], file: FromPath[str]
) -> Response[bytes]:
    return _calendar(request, acct, _name(file))


router = Router(
    path="/card",
    route_handlers=[
        site_card, event_card, day_card, month_card, site_calendar_card, user_calendar_card,
    ],
)  # fmt: skip
