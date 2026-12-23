"""Feeds of a calendar, next to its page: `feed.ics` for calendar apps, `feed.xml` (RSS)."""

from __future__ import annotations

import hashlib
from datetime import timedelta

from litestar import Request, Response, Router, get
from litestar.exceptions import NotFoundException
from litestar.params import FromPath

from .. import dates, db, feeds, i18n, services
from ..config import settings


def _shown(events: list[dict]) -> list[dict]:
    return [e for e in events if not (e["hidden"] or e["owner_banned"])]


def _feed(request: Request, acct: str | None, slug: str, kind: str) -> Response[str]:
    """Only what anyone with the link may see: the reader's app has no login. The language is
    the URL's (`/lt/calendar/...`), else English, so the answer is the same for everybody."""
    lang = i18n.explicit_lang(request) or i18n.SOURCE_LANG
    today = dates.today()
    with db.read() as conn:
        c = services.get_calendar_by_path(conn, acct, slug)
        if not services.can_view_calendar(c, None):
            raise NotFoundException()
        (c,) = services.translate_calendars(conn, [c], lang)
        if kind == "ics":
            events = _shown(services.calendar_events(conn, c["id"], feeds.ics_years(today)))
            services.translate_events(conn, events, lang)
            body = feeds.ics(c, events)
        else:
            since = [today - timedelta(days=n) for n in range(feeds.RSS_DAYS)]
            by_day: dict[tuple, list[dict]] = {}
            for year in {d.year for d in since}:
                for e in _shown(services.calendar_events(conn, c["id"], (year,))):
                    by_day.setdefault((year, e["month"], e["day"]), []).append(e)
            days = [(d, got) for d in since if (got := by_day.get((d.year, d.month, d.day)))]
            services.translate_events(conn, [e for _, got in days for e in got], lang)
            prefix = "" if lang == i18n.SOURCE_LANG else f"/{lang}"
            self_url = settings.url(f"{prefix}{services.calendar_url(c)}/feed.xml")
            body = feeds.rss(c, days, self_url, lang)
    etag = '"' + hashlib.sha256(body.encode()).hexdigest()[:20] + '"'
    headers = {"etag": etag, "cache-control": "public, max-age=3600"}
    if request.headers.get("if-none-match") == etag:
        return Response(None, status_code=304, headers=headers)
    # Litestar adds the charset to text/* itself
    media = "text/calendar" if kind == "ics" else "application/rss+xml; charset=utf-8"
    return Response(body, media_type=media, headers=headers)


@get("/calendar/{slug:str}/feed.ics", sync_to_thread=True)
def site_ics(request: Request, slug: FromPath[str]) -> Response[str]:
    return _feed(request, None, slug, "ics")


@get("/calendar/{slug:str}/feed.xml", sync_to_thread=True)
def site_rss(request: Request, slug: FromPath[str]) -> Response[str]:
    return _feed(request, None, slug, "rss")


@get("/user/{acct:str}/calendar/{slug:str}/feed.ics", sync_to_thread=True)
def user_ics(request: Request, acct: FromPath[str], slug: FromPath[str]) -> Response[str]:
    return _feed(request, acct, slug, "ics")


@get("/user/{acct:str}/calendar/{slug:str}/feed.xml", sync_to_thread=True)
def user_rss(request: Request, acct: FromPath[str], slug: FromPath[str]) -> Response[str]:
    return _feed(request, acct, slug, "rss")


router = Router(path="/", route_handlers=[site_ics, site_rss, user_ics, user_rss])
