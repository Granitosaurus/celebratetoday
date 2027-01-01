"""Public and per-user pages: today, day pages, the library of events, calendars, profiles."""

from __future__ import annotations

import calendar
import re
from datetime import date
from typing import Annotated

from litestar import Request, Router, get, post
from litestar.datastructures import Cookie
from litestar.di import NamedDependency
from litestar.enums import RequestEncodingType
from litestar.exceptions import NotFoundException
from litestar.params import Body, FromPath, FromQuery, QueryParameter
from litestar.response import Redirect, Response, Template

from .. import cards, dates, db, i18n, services, ui
from ..config import ANDROID_APP_COOKIE, settings
from ..web import clippings_name, flash, render, require_login, write_rate_limit
from .auth import _login_url, _safe_next

Form = Annotated[dict[str, str], Body(media_type=RequestEncodingType.URL_ENCODED)]
# A form with fields that can be there several times (countries, dates, links): then a list.
ListForm = Annotated[dict[str, str | list[str]], Body(media_type=RequestEncodingType.URL_ENCODED)]
PAGE = 60
FIND = 24  # events per page of "Add events" on a calendar page
BROWSE_EACH_WAY = 30  # stories sent on either side of the one a calendar page shows


def _back(request: Request, fallback: str) -> str:
    """Local referer, so a form posted from a list returns to that list."""
    ref = request.headers.get("referer", "")
    base = settings.base_url
    if ref.startswith(base + "/"):
        return ref[len(base) :]
    return fallback


def _followed(conn, user: dict | None) -> set[int]:
    """Ids of the calendars the viewer follows (shows the follow buttons' state)."""
    return {c["id"] for c in services.subscribed_calendars(conn, user)} if user else set()


def _shown_date(month: int, day: int, year: int) -> date:
    """That day in `year` for a dateline; Feb 29 in a common year shows as Feb 28."""
    try:
        return date(year, month, day)
    except ValueError:
        return date(year, month, day - 1)


def _year(value: int | None) -> int:
    return value if value and 2000 <= value <= 2100 else dates.today().year


def _story(value: str) -> int:
    """`?story=<n>`: which event a carousel shows without JavaScript; anything odd is the first."""
    return int(value) if value.isdecimal() and len(value) < 4 else 0


def _decorate(conn, user, events: list[dict], lang: str) -> dict:
    """Context every event list needs: `_marks`, and the public calendar each card names in its
    corner."""
    corner = services.event_calendars(conn, [e["id"] for e in events], lang)
    return _marks(conn, user, events) | {"event_cal": corner}


def _marks(conn, user, events: list[dict]) -> dict:
    """What the viewer did with these events: which ones they liked, and their calendars."""
    ids = [e["id"] for e in events]
    mine = services.user_calendars(conn, user["id"]) if user else []
    return {
        "liked": services.liked_event_ids(conn, user, ids),
        "my_calendars": mine,
        "clipped": services.clipped_events(conn, user, ids),
        "clip_to": services.clip_choices(conn, user, mine),
    }


# ------------------------------------------------------------------------- days


@get("/", sync_to_thread=True)
def index(
    request: Request,
    user: NamedDependency[dict | None],
    d: FromQuery[str] = "",
    names: FromQuery[str] = "",
    row: FromQuery[str] = "",
    feat: FromQuery[str] = "",
    story: FromQuery[str] = "",
    date_: Annotated[str, QueryParameter(name="date")] = "",
) -> Template:
    """The front page: today's stories from the Official calendar, a section per curated
    calendar (`services.FRONT_*`), the month as a crossword, calendars as classifieds.
    `d` (mm-dd) is the browser's own day, set by app.js when it differs from UTC's; `names` is
    the country whose name days to show, `row` the calendar slug of the three-up row,
    `feat` (`slug.n`) the event an "of the day" card shows and `story` (a number, the lead is 0)
    which of today's stories leads (the arrows' links without JavaScript); `date` (mm-dd)
    shows the front page of another day, a link anyone can share (it wins over `d`)."""
    today = dates.today()
    scoped = dates.parse_key(date_)
    if scoped == (2, 29) and not dates.is_leap(today.year):
        scoped = None  # no such day this year: today's paper
    month, day = scoped or dates.parse_key(d) or (today.month, today.day)
    try:
        shown = date(today.year, month, day)
    except ValueError:  # Feb 29 asked for in a common year
        shown = today
    lang = i18n.request_lang(request, user)
    page_lang = ui.page_lang(lang, "index.html.jinja")
    with db.read() as conn:
        front = services.front_page(conn, user, month, day, today.year, lang)
        every = [
            *([front["lead"]] if front["lead"] else []),
            *front["stories"],
            *(e for f in front["features"] for e in f["events"]),
            *(e for r in front["row"] for e in r["events"]),
        ]
        ctx = _decorate(conn, user, every, lang)
        # The name-day and country calendars are one ad each (they have their own boxes
        # above), not dozens.
        calendars = [
            c
            for c in services.listed_calendars(conn, limit=500)
            if not (
                c["owner_id"] is None
                and (c["slug"].startswith(services.FRONT_NAME_DAYS_PREFIX) or c["country"])
            )
        ][:7]
        country_cals = services.country_calendars(conn)
        services.translate_calendars(conn, calendars, lang)
        intl = services.international_calendar(conn)
        if intl:
            services.translate_calendars(conn, [intl], lang)
        covers = services.cover_events(
            conn, [c["id"] for c in [*calendars, *([intl] if intl else [])]], per=6
        )
        grid = services.month_emoji(conn, month, today.year)
        liked_calendars = services.liked_calendar_ids(
            conn, user, [c["id"] for c in [*calendars, *([intl] if intl else [])]]
        )
        followed = _followed(conn, user)
    countries_with_names = [nd["country"] for nd in front["name_days"]]
    names_shown = next(
        (c for c in (names.upper(), front["name_days_first"]) if c in countries_with_names),
        countries_with_names[0] if countries_with_names else "",
    )
    # `feat=animals.2`: which event an "of the day" card shows (its arrows without JS)
    feat_slug, _, feat_n = feat.partition(".")
    feat_shown = {feat_slug: int(feat_n)} if feat_n.isdigit() else {}
    row_slugs = [r["calendar"]["slug"] for r in front["row"]]
    row_shown = row if row in row_slugs else (row_slugs[0] if row_slugs else "")
    days_in_year = 366 if dates.is_leap(today.year) else 365
    doy = dates.day_of_year(month, day, today.year)
    return render(
        request,
        "index.html.jinja",
        user=user,
        front=True,
        dateline_day=shown,
        today_key=dates.key(month, day),
        scoped_key=dates.key(*scoped) if scoped else "",
        label=dates.label(month, day, page_lang),
        doy=doy,
        days_left=days_in_year - doy,
        days_in_year=days_in_year,
        moon=dates.moon(shown),
        names_shown=names_shown,
        row_shown=row_shown,
        feat_shown=feat_shown,
        story_shown=_story(story),
        month=month,
        day=day,
        month_heading=dates.month_name(month, page_lang),
        month_days=dates.DAYS_IN_MONTH[month - 1]
        if month != 2 or dates.is_leap(today.year)
        else 28,
        month_lead=calendar.monthrange(today.year, month)[0],
        grid=grid,
        calendars=calendars,
        intl=intl,
        country_count=len(country_cals),
        covers=covers,
        liked_calendars=liked_calendars,
        followed=followed,
        countries=services.COUNTRIES,
        content_lang=lang,
        **_scoped_share(scoped, front, lang),
        **front,
        **ctx,
    )


def _scoped_share(scoped: tuple[int, int] | None, front: dict, lang: str) -> dict:
    """What a shared `/?date=` link previews as: that day, at its own address (sites fetch the
    og:url they are given, and the canonical `/` would be today's)."""
    if not scoped:
        return {}
    key = dates.key(*scoped)
    stories = [*([front["lead"]] if front["lead"] else []), *front["stories"]]
    return {
        "share_path": f"{i18n.lang_path(lang, '/')}?date={key}",
        "card_url": cards.url(f"day/{key}", cards.for_day(*scoped, stories, lang), lang),
    }


@get("/today", sync_to_thread=True)
def today(
    request: Request, user: NamedDependency[dict | None], day: FromQuery[str] = ""
) -> Template:
    """Bare list of today's events. The server only knows UTC, so without `?day=mm-dd` the
    page renders UTC's today and app.js swaps in the browser's local day when they differ."""
    now = dates.today()
    md = dates.parse_key(day)
    month, dom = md or (now.month, now.day)
    lang = i18n.request_lang(request, user)
    with db.read() as conn:
        events = services.translate_events(
            conn, services.day_events(conn, user, month, dom, now.year), lang
        )
        ctx = _decorate(conn, user, events, lang)
    return render(
        request,
        "today.html.jinja",
        user=user,
        noindex=bool(request.url.query),
        events=events,
        label=dates.label(month, dom, ui.page_lang(lang, "today.html.jinja")),
        key=dates.key(month, dom),
        nudge=md is None,
        now_key=dates.key(now.month, now.day),
        content_lang=lang,
        **ctx,
    )


@get("/{key:str}", sync_to_thread=True)
def day_page(
    request: Request,
    user: NamedDependency[dict | None],
    key: FromPath[str],
    y: FromQuery[int | None] = None,
) -> Template | Redirect:
    """`/07-20` is a day; `/201` is day-of-year 201, redirected to its `/mm-dd`."""
    year = _year(y)
    if key.isdigit():
        md = dates.from_day_of_year(int(key), year)
        if not md:
            raise NotFoundException()
        return Redirect(f"/{dates.key(*md)}", status_code=302)
    md = dates.parse_key(key)
    if not md:
        raise NotFoundException()
    month, day = md
    (pm, pd), (nm, nd) = dates.prev_next(month, day)
    lang = i18n.request_lang(request, user)
    with db.read() as conn:
        events = services.translate_events(
            conn, services.day_events(conn, user, month, day, year), lang
        )
        ctx = _decorate(conn, user, events, lang)
    grouped = services.group_day(events, ctx["event_cal"])
    card = cards.for_day(month, day, grouped["stories"] or events, lang)
    return render(
        request,
        "day.html.jinja",
        **grouped,
        card_url=cards.url(f"day/{key}", card, lang),
        dateline_day=_shown_date(month, day, year),
        dateline_href=f"/{dates.key(month, day)}",
        user=user,
        key=key,
        month=month,
        day=day,
        year=year,
        label=dates.label(month, day, ui.page_lang(lang, "day.html.jinja")),
        doy=dates.day_of_year(month, day, year),
        prev_key=dates.key(pm, pd),
        next_key=dates.key(nm, nd),
        events=events,
        countries=services.COUNTRIES,
        tags=services.TAGS,
        content_lang=lang,
        **ctx,
    )


@get("/month/{month:int}", sync_to_thread=True)
def month_page(
    request: Request, user: NamedDependency[dict | None], month: FromPath[int]
) -> Template:
    if not 1 <= month <= 12:
        raise NotFoundException()
    year = dates.today().year
    lang = i18n.request_lang(request, user)
    with db.read() as conn:
        counts = {d: n for (m, d), n in services.counts_by_date(conn, user, month=month).items()}
        # Each day shows its stories (the Official calendar's events), like the front page.
        by_day = services.month_stories(conn, month, year)
        if not by_day:  # no Official calendar: the whole library
            events, _ = services.list_events(conn, user, month=month, sort="date", limit=2000)
            for e in events:
                by_day.setdefault(e["day"], []).append(e)
        services.translate_events(conn, [e for day in by_day.values() for e in day[:2]], lang)
    return render(
        request,
        "month.html.jinja",
        user=user,
        month=month,
        lead=calendar.monthrange(year, month)[0],
        today_day=dates.today().day if dates.today().month == month else 0,
        content_lang=lang,
        month_name=dates.month_name(month),
        prev_month=12 if month == 1 else month - 1,
        next_month=1 if month == 12 else month + 1,
        days=range(1, dates.DAYS_IN_MONTH[month - 1] + 1),
        counts=counts,
        by_day=by_day,
        card_url=cards.url(f"month/{month}", cards.for_month(month, by_day, lang), lang),
        key=dates.key,
    )


# ----------------------------------------------------------------------- events


@get("/events", sync_to_thread=True)
def library(
    request: Request,
    user: NamedDependency[dict | None],
    q: FromQuery[str] = "",
    tag: FromQuery[str] = "",
    country: FromQuery[str] = "",
    tab: FromQuery[str] = "public",
    view: FromQuery[str] = "all",
    day: FromQuery[str] = "",
    sort: FromQuery[str] = "likes",
    page: FromQuery[int] = 1,
    story: FromQuery[str] = "",
) -> Template:
    """The one place to browse events. Tabs pick the pool (public library / mine), the
    filters narrow it, and the calendar widget shows how many of the matches fall on each
    day. "All" lists the matches; "By day" steps through them one day at a time.
    `story` (a number, the first is 0) is which of the listed events the carousel shows (its
    arrows without JavaScript)."""
    page = max(1, page)
    today = dates.today()
    mine = tab == "mine" and user is not None
    by_day = view == "day"
    if by_day and sort == "date":
        sort = "likes"  # every event is on the same day; "by date" means nothing here
    md = dates.parse_key(day)
    nudge = by_day and md is None  # no explicit day: today, until the browser says otherwise
    month, dom = (md or (today.month, today.day)) if by_day else (0, 0)
    filters = {"q": q, "tag": tag, "scope": country, "mine": mine, "year": today.year}
    lang = i18n.request_lang(request, user)
    with db.read() as conn:
        if by_day:
            events, total = services.list_events(
                conn, user, month=month, day=dom, sort=sort, limit=500, **filters
            )
        else:
            events, total = services.list_events(
                conn, user, sort=sort, limit=PAGE, offset=(page - 1) * PAGE, **filters
            )
        services.translate_events(conn, events, lang)
        counts = services.counts_by_date(conn, user, **filters)
        ctx = _decorate(conn, user, events, lang)
        tag_counts = services.tag_counts(conn)
    # Weekday of the 1st of each month this year (Monday = 0), to lay the grids out.
    leads = [calendar.monthrange(today.year, n)[0] for n in range(1, 13)]
    prev_day = next_day = None
    if by_day:
        # Arrows hop to the nearest day (wrapping round the year) that has matching events.
        busy = sorted(md_ for md_, n in counts.items() if n and md_ != (month, dom))
        if busy:
            after = [md_ for md_ in busy if md_ > (month, dom)]
            before = [md_ for md_ in busy if md_ < (month, dom)]
            next_day = (after or busy)[0]
            prev_day = (before or busy)[-1]
    return render(
        request,
        "library.html.jinja",
        user=user,
        # Every filter/sort/page/view combination is its own URL; only the bare /events is
        # worth indexing (crawlers followed 12k of these in a day, 2026-12-17).
        noindex=bool(request.url.query),
        nofollow=True,
        events=events,
        total=total,
        page=page,
        pages=max(1, -(-total // PAGE)),
        story_shown=_story(story),
        q=q,
        tag=tag,
        country=country,
        tab="mine" if mine else "public",
        view="day" if by_day else "all",
        sort=sort,
        day_key=dates.key(month, dom) if by_day else "",
        day_label=dates.label(month, dom, ui.page_lang(lang, "library.html.jinja"))
        if by_day
        else "",
        nudge=nudge,
        now_key=dates.key(today.month, today.day),
        year=today.year,
        months=[
            (n, dates.month_name(n), range(1, dates.DAYS_IN_MONTH[n - 1] + 1), leads[n - 1])
            for n in range(1, 13)
        ],
        counts=counts,
        prev_day=dates.key(*prev_day) if prev_day else "",
        next_day=dates.key(*next_day) if next_day else "",
        tags=services.TAGS,
        tag_counts=tag_counts,
        countries=services.COUNTRIES,
        month_names=dates.MONTH_NAMES,
        key=dates.key,
        content_lang=lang,
        **ctx,
    )


def _event_data(data: dict) -> dict:
    """Form fields -> service input: `tags` (a space-separated hidden field kept up to date
    by the tag picker) plus whatever is still typed in its box. Unknown tags are dropped."""
    data = dict(data)
    data["tags"] = f"{data.get('tags', '')} {data.get('tag_entry', '')}".replace(",", " ")
    return data


def _form_context(data: dict | None = None, event: dict | None = None) -> dict:
    """What the event form shows: `data` as an event row or as just posted. `event` is the one
    being edited. Fields with several boxes always have one to show."""
    form = dict(data or {})
    if "also_in" in form:  # a row
        form["scope"], form["url"] = services.countries_of(form), services.links_of(form)
    for field in ("scope", "date", "url"):
        v = form.get(field) or []
        form[field] = [x for x in ([v] if isinstance(v, str) else v) if x] or [""]
    if isinstance(form.get("tags"), list):
        form["tags"] = " ".join(form["tags"])
    return {
        "form": form,
        "countries": services.COUNTRIES,
        "tags": services.TAGS,
        "month_names": dates.MONTH_NAMES,
        "max_tags": services.MAX_TAGS,
        "max_links": services.MAX_LINKS,
        "max_countries": services.MAX_COUNTRIES,
        "max_dates": services.MAX_DATES,
        "years": (services.YEAR_MIN, services.YEAR_MAX),
        "dates_locked": bool(event) and services.dates_locked(event),
    }


@get("/events/new", guards=[require_login], sync_to_thread=True)
def event_new(
    request: Request,
    user: NamedDependency[dict | None],
    date: FromQuery[str] = "",
    name: FromQuery[str] = "",
    country: FromQuery[str] = "",
) -> Template:
    md = dates.parse_key(date)
    prefill_today = md is None  # no date asked for: today (the browser corrects to its own day)
    if prefill_today:
        t = dates.today()
        md = (t.month, t.day)
    form = {"name": name, "month": md[0], "day": md[1]}
    if country.upper() in services.COUNTRIES:  # "add a day in Lithuania" from the front page
        form["scope"] = country.upper()
    return render(
        request, "event_form.html.jinja", user=user, event=None, prefill_today=prefill_today,
        **_form_context(form),
    )  # fmt: skip


@post("/events/new", guards=[require_login], middleware=write_rate_limit, sync_to_thread=True)
def event_create(
    request: Request, user: NamedDependency[dict | None], data: ListForm
) -> Template | Redirect:
    data = _event_data(data)
    try:
        with db.connect() as conn:
            e = services.create_event(conn, user, data)
            if data.get("visibility") == "public":
                e = services.submit_event(conn, user, e["id"])
    except services.InputError as exc:
        return render(
            request, "event_form.html.jinja", status_code=400, user=user, event=None,
            error=exc, **_form_context(data),
        )  # fmt: skip
    flash(
        request,
        "Event added. It's in review for the public library."
        if e["status"] == "pending"
        else "Event added. It's private until you submit it to the library.",
        "success",
    )
    return Redirect(services.event_url(e))


def _event_or_404(conn, slug: str, user: dict | None) -> dict:
    e = services.get_event_by_slug(conn, slug)
    if not services.can_view_event(conn, e, user):
        raise NotFoundException()
    return e


@get("/e/{slug:str}", sync_to_thread=True)
def event_page(
    request: Request, user: NamedDependency[dict | None], slug: FromPath[str]
) -> Template:
    lang = i18n.request_lang(request, user)
    with db.read() as conn:
        e = services.next_date(conn, _event_or_404(conn, slug, user))
        # "Also on this day": the day's other stories, like a related-articles column.
        _, also = services.site_calendar_day(
            conn, services.INTERNATIONAL_SLUG, e["month"], e["day"], e["year"] or dates.today().year
        )
        also = [a for a in also if a["id"] != e["id"]][:6]
        services.translate_events(conn, [e, *also], lang)
        ctx = _decorate(conn, user, [e], lang)
        homes = services.translate_calendars(
            conn, services.event_home_calendars(conn, e["id"]), lang
        )
        sources = services.event_sources(conn, e)
        # A person's own list of dates; a library day's come from a rule nobody needs listed.
        own = services.event_dates(conn, e) if e["moves"] and e["owner_id"] is not None else []
    page_lang = ui.page_lang(lang, "event.html.jinja")
    return render(
        request,
        "event.html.jinja",
        user=user,
        e=e,
        also=also,
        homes=homes,
        sources=sources,
        own_dates=[
            (dates.key(d.month, d.day), dates.label(d.month, d.day, page_lang), d.year) for d in own
        ],
        day_key=dates.key(e["month"], e["day"]),
        dateline_day=_shown_date(e["month"], e["day"], e["year"] or dates.today().year),
        dateline_href=f"/{dates.key(e['month'], e['day'])}",
        can_edit=services.can_edit_event(e, user),
        label=dates.label(e["month"], e["day"], page_lang),
        countries=services.COUNTRIES,
        tags=services.TAGS,
        noindex=e["status"] != "public",
        card_url=cards.url(f"event/{e['slug']}", cards.for_event(e, lang), lang),
        content_lang=lang,
        **ctx,
    )


@get("/e/{slug:str}/edit", guards=[require_login], sync_to_thread=True)
def event_edit(
    request: Request, user: NamedDependency[dict | None], slug: FromPath[str]
) -> Template:
    with db.read() as conn:
        e = _event_or_404(conn, slug, user)
        on = services.event_dates(conn, e)
    if not services.can_edit_event(e, user):
        raise NotFoundException()
    form = {**e, "repeat": "dates" if on else "yearly", "date": [d.isoformat() for d in on]}
    return render(request, "event_form.html.jinja", user=user, event=e, **_form_context(form, e))


@post(
    "/e/{slug:str}/edit", guards=[require_login], middleware=write_rate_limit, sync_to_thread=True
)
def event_update(
    request: Request, user: NamedDependency[dict | None], slug: FromPath[str], data: ListForm
) -> Template | Redirect:
    data = _event_data(data)
    with db.connect() as conn:
        e = _event_or_404(conn, slug, user)
        if not services.can_edit_event(e, user):
            raise NotFoundException()
        try:
            was = e["status"]
            e = services.update_event(conn, user, e["id"], data)
        except services.InputError as exc:
            return render(
                request, "event_form.html.jinja", status_code=400, user=user, event=e,
                error=exc, **_form_context(data, e),
            )  # fmt: skip
    if was == "public" and e["status"] == "pending":
        flash(
            request, "Saved. The change is in review before it shows in the library again.", "info"
        )
    else:
        flash(request, "Saved.", "success")
    return Redirect(services.event_url(e))


@post("/e/{slug:str}/{action:str}", guards=[require_login], sync_to_thread=True)
def event_action(
    request: Request,
    user: NamedDependency[dict | None],
    slug: FromPath[str],
    action: FromPath[str],
) -> Redirect:
    try:
        with db.connect() as conn:
            e = _event_or_404(conn, slug, user)
            if action == "submit":
                services.submit_event(conn, user, e["id"])
                flash(request, "Submitted. An admin will look at it.", "success")
            elif action == "withdraw":
                services.withdraw_event(conn, user, e["id"])
                flash(request, "It's private again.", "success")
            elif action == "delete":
                services.delete_event(conn, user, e["id"])
                flash(request, "Event deleted.", "success")
                return Redirect("/events?tab=mine")
            else:
                raise NotFoundException()
    except services.InputError as exc:
        flash(request, exc, "error")
    return Redirect(_back(request, f"/e/{slug}"))


# --------------------------------------------------------------------- calendars


MY_CALENDARS = "/calendars?tab=mine"
NEW_CALENDAR = MY_CALENDARS + "#new-calendar"


@get("/calendars", sync_to_thread=True)
def calendars(
    request: Request,
    user: NamedDependency[dict | None],
    sort: FromQuery[str] = "likes",
    tab: FromQuery[str] = "public",
    tag: FromQuery[str] = "",
) -> Template:
    """Two tabs, as on /events: the listed calendars (of one kind with `tag`), and "mine",
    everything the viewer made (private or not) with the form for a new one. A visitor's "mine"
    says why to log in."""
    lang = i18n.request_lang(request, user)
    mine = tab == "mine"
    if tag not in services.CALENDAR_TAGS:
        tag = ""
    intl = None
    with db.read() as conn:
        if mine:
            rows = services.user_calendars(conn, user["id"]) if user else []
        else:
            rows = services.listed_calendars(conn, sort=sort, limit=500, tag=tag)
            intl = None if tag else services.international_calendar(conn)
        shown = [*rows, *([intl] if intl else [])]
        if not mine:  # one's own stay as written
            services.translate_calendars(conn, shown, lang)
        ids = [c["id"] for c in shown]
        covers = services.cover_events(conn, ids)
        liked = services.liked_calendar_ids(conn, user, ids)
        followed = _followed(conn, user)
    return render(
        request, "calendars.html.jinja", user=user, calendars=rows, covers=covers,
        liked=liked, followed=followed, intl=intl, sort=sort, content_lang=lang,
        tab="mine" if mine else "public", tag=tag, tags=services.CALENDAR_TAGS, noindex=mine,
    )  # fmt: skip


# ----------------------------------------------------------------- the Pebble watch


@get("/pebble/link", sync_to_thread=True)
def pebble_link(
    request: Request, user: NamedDependency[dict | None], code: FromQuery[str] = ""
) -> Template:
    """Opened in a real browser from a device's app (the watchapp's settings, or the Android
    app's widget settings): log in, then confirm the code."""
    with db.read() as conn:
        status = services.watch_link_status(conn, code) if code else ""
        device = services.watch_link_device(conn, code)
    return render(
        request,
        "pebble_link.html.jinja",
        user=user,
        code=code,
        status=status,
        device=device,
        noindex=True,
    )


@post("/pebble/link", guards=[require_login], middleware=write_rate_limit, sync_to_thread=True)
def pebble_link_confirm(
    request: Request, user: NamedDependency[dict | None], data: Form
) -> Redirect:
    try:
        with db.connect() as conn:
            device = services.watch_link_device(conn, data.get("code", ""))
            services.confirm_watch_link(conn, user, data.get("code", ""))
    except services.InputError as exc:
        flash(request, exc, "error")
        return Redirect("/pebble/link")
    flash(
        request,
        "{device} linked. Go back to the {app}: your calendars show up there.",
        "success",
        device=device["name"],
        app=device["app"],
    )
    return Redirect("/my/watches")


@get("/my/watches", guards=[require_login], sync_to_thread=True)
def my_watches(request: Request, user: NamedDependency[dict | None]) -> Template:
    if user is None:
        raise NotFoundException()
    with db.read() as conn:
        links = services.user_watch_links(conn, user["id"])
    return render(
        request,
        "my_watches.html.jinja",
        user=user,
        links=links,
        devices=services.LINK_DEVICES,
        noindex=True,
    )


@post("/my/watches/{link_id:int}/remove", guards=[require_login], sync_to_thread=True)
def watch_remove(
    request: Request, user: NamedDependency[dict | None], link_id: FromPath[int]
) -> Redirect:
    with db.connect() as conn:
        services.revoke_watch_link(conn, user, link_id)
    flash(request, "Watch removed. Its phone can no longer read your calendars.", "success")
    return Redirect("/my/watches")


@get("/mytoday", sync_to_thread=False)
def mytoday(request: Request) -> Redirect:
    """My today is the top of /my now; old links (and a `?day=`) land there."""
    query = f"?{request.url.query}" if request.url.query else ""
    return Redirect(f"/my{query}#today", status_code=301)


@post("/mytoday/{action:str}", guards=[require_login], sync_to_thread=True)
def mytoday_subscribe(
    request: Request, user: NamedDependency[dict | None], action: FromPath[str], data: Form
) -> Redirect:
    """Follow a calendar (`calendar_id`) or stop, from /mytoday or a calendar page (the
    no-JavaScript path of the follow buttons; the URLs keep the old word)."""
    if action not in ("subscribe", "unsubscribe"):
        raise NotFoundException()
    try:
        cid = int(data.get("calendar_id", ""))
        with db.connect() as conn:
            c = services.set_subscription(conn, user, cid, action == "subscribe")
        if action == "subscribe":
            flash(
                request, "Following “{title}”: it shows on My today.", "success", title=c["title"]
            )
        else:
            flash(request, "Stopped following “{title}”.", "success", title=c["title"])
    except ValueError:
        flash(request, "Pick a calendar.", "error")
    except services.InputError as exc:
        flash(request, exc, "error")
    return Redirect(_back(request, "/my#following"))


@get("/my/calendars", sync_to_thread=False)
def my_calendars_moved() -> Redirect:
    return Redirect(MY_CALENDARS, status_code=301)


def _tokens_page(request: Request, user: dict, new_token: str = "", status_code: int = 200):
    with db.read() as conn:
        tokens = services.user_access_tokens(conn, user["id"])
    return render(
        request,
        "my_tokens.html.jinja",
        status_code=status_code,
        user=user,
        tokens=tokens,
        new_token=new_token,
        mcp_url=settings.url("/mcp"),
        api_url=settings.url("/api/v1"),
        default_rate=services.TOKEN_RATE_DEFAULT,
        max_rate=services.TOKEN_RATE_MAX,
        noindex=True,
    )


@get("/my/tokens", guards=[require_login], sync_to_thread=True)
def my_tokens(request: Request, user: NamedDependency[dict | None]) -> Template:
    if user is None:
        raise NotFoundException()
    return _tokens_page(request, user)


@post("/my/tokens", guards=[require_login], middleware=write_rate_limit, sync_to_thread=True)
def token_create(request: Request, user: NamedDependency[dict | None], data: Form) -> Template:
    """Shows the new token on this response only (never stored, never in a flash cookie)."""
    if user is None:
        raise NotFoundException()
    try:
        with db.connect() as conn:
            _, token = services.create_access_token(
                conn,
                user,
                data.get("name", ""),
                trust="trusted" if data.get("trusted") else "standard",
                rate_limit=data.get("rate_limit"),
            )
    except services.InputError as exc:
        flash(request, exc, "error")
        return _tokens_page(request, user, status_code=400)
    response = _tokens_page(request, user, new_token=token)
    response.headers["cache-control"] = "no-store"
    return response


@post("/my/tokens/{token_id:int}/revoke", guards=[require_login], sync_to_thread=True)
def token_revoke(
    request: Request, user: NamedDependency[dict | None], token_id: FromPath[int]
) -> Redirect:
    with db.connect() as conn:
        services.revoke_access_token(conn, user, token_id)
    flash(request, "Token revoked. Whatever used it can no longer read anything.", "success")
    return Redirect("/my/tokens")


@get("/my", guards=[require_login], sync_to_thread=True)
def mine(
    request: Request,
    user: NamedDependency[dict | None],
    day: FromQuery[str] = "",
    story: FromQuery[str] = "",
) -> Template:
    """Everything that's yours, top to bottom: today in the calendars you follow (like /today,
    the server renders UTC's day and app.js swaps in the browser's own with `?day=mm-dd`), the
    calendars you follow, the two ways to add more, then every event you made with where it
    stands. The calendars you made are on /calendars?tab=mine. `story` (a number, the first is
    0) is which of today's events the carousel shows (its arrows without JavaScript)."""
    now = dates.today()
    md = dates.parse_key(day)
    if md == (2, 29) and not dates.is_leap(now.year):
        md = None
    month, dom = md or (now.month, now.day)
    lang = i18n.request_lang(request, user)
    with db.read() as conn:
        followed = services.subscribed_calendars(conn, user)
        todays = services.today_events(conn, followed, date(now.year, month, dom), lang)
        services.translate_calendars(conn, followed, lang)
        ctx = _decorate(conn, user, todays, lang)
        # a card names the calendar that brought it here, not the event's usual one
        by_id = {c["id"]: c for c in followed}
        ctx["event_cal"] = {e["id"]: by_id[e["calendars"][0]] for e in todays}
        taken = {c["id"] for c in followed}
        intl = services.international_calendar(conn)
        rows = services.user_calendars(conn, user["id"])
        choices = [
            c
            for c in [
                *([intl] if intl else []),
                *rows,
                *services.listed_calendars(conn, limit=200),
            ]
            if c["id"] not in taken
        ]
        events = services.user_events(conn, user["id"])
    in_review = sum(1 for e in events if e["status"] == "pending") + sum(
        1 for c in rows if c["is_public"] and c["listing"] == "pending"
    )
    return render(
        request, "my_calendars.html.jinja", user=user, noindex=True,
        today_events=todays, today_label=dates.label(month, dom), story_shown=_story(story),
        day_query=f"day={dates.key(month, dom)}&" if md else "", followed_calendars=followed,
        choices=list({c["id"]: c for c in choices}.values()),
        key=dates.key(month, dom), nudge=md is None, now_key=dates.key(now.month, now.day),
        calendars=rows, events=events, in_review=in_review,
        new_event_key=dates.key(month, dom), content_lang=lang, **ctx,
    )  # fmt: skip


@post("/my/calendars", guards=[require_login], middleware=write_rate_limit, sync_to_thread=True)
def calendar_create(request: Request, user: NamedDependency[dict | None], data: Form) -> Redirect:
    try:
        with db.connect() as conn:
            c = services.create_calendar(
                conn, user, data.get("title"), data.get("blurb"), data.get("emoji"),
                data.get("visibility", "private"),
            )  # fmt: skip
            if data.get("start") == "international" and (
                off := services.international_calendar(conn)
            ):
                ids = [e["id"] for e in services.calendar_events(conn, off["id"])]
                services.add_calendar_events(conn, user, c["id"], ids)
    except services.InputError as exc:
        flash(request, exc, "error")
        return Redirect(NEW_CALENDAR)
    flash(request, "Calendar created. Add events from the library.", "success")
    return Redirect(services.calendar_url(c) + "/edit")


def _browse(conn, user, c: dict, events: list[dict], story: str, this_year: bool) -> dict:
    """Context of a calendar page's carousel: a window of its events around the one on show,
    `story` (its place in the calendar's year) or else the first from today on, or the year's
    first when the page is on another year. Name-day calendars
    have thousands of events, too many to send as stories."""
    # An event taken down since, or made private by someone else, keeps its line but no story.
    events = [
        e
        for e in events
        if not (e["hidden"] or e["owner_banned"])
        and (e["status"] == "public" or e["owner_id"] == c["owner_id"])
    ]
    today, total = dates.today(), len(events)
    since = (today.month, today.day) if this_year else (1, 1)
    coming = (i for i, e in enumerate(events) if (e["month"], e["day"]) >= since)
    at = int(story) if story.isdecimal() and len(story) < 6 else next(coming, 0)
    at = at if at < total else 0
    if total > 2 * BROWSE_EACH_WAY + 1:
        first = (at - BROWSE_EACH_WAY) % total
        window = [events[(first + i) % total] for i in range(2 * BROWSE_EACH_WAY + 1)]
    else:
        first, window = 0, events
    ctx = _marks(conn, user, window)
    return {
        "browse": window,
        "browse_at": (at - first) % total if total else 0,
        "browse_first": first,
        "browse_total": total,
        "browse_prev": (at - 1) % total if total else 0,
        "browse_next": (at + 1) % total if total else 0,
        "liked_events": ctx["liked"],
        "clipped": ctx["clipped"],
        "clip_to": ctx["clip_to"],
        "countries": services.COUNTRIES,
    }


def _find_events(
    conn, user: dict, c: dict, lang: str, year: int, find: str, tag: str, page: int
) -> dict:
    """The events "Add events" offers on someone's own calendar: the library's and their own as
    on /events, most liked first, narrowed by name and tag."""
    page = max(1, page)
    events, total = services.list_events(
        conn, user, q=find, tag=tag, year=year, limit=FIND, offset=(page - 1) * FIND
    )
    services.translate_events(conn, events, lang)
    following = {"add": 1, "find": find, "tag": tag, "y": year, "p": page + 1}
    return {
        "events": events,
        "has": services.events_in_calendar(conn, c["id"], [e["id"] for e in events]),
        "calendar": services.clip_id(c),
        "next": following if page * FIND < total else None,
    }


def _calendar_page(
    request,
    user,
    acct: str | None,
    slug: str,
    template: str,
    story: str | None = None,
    y: int | None = None,
    add: tuple[str, str, int] | None = None,
    **extra,
) -> Template | Redirect:
    """The calendar as it falls in the year `y` (this year without it). `story` is None for
    the edit page, which has no carousel and lists everything in the calendar once. `add`
    (search, tag, page) opens "Add events" on one's own calendar; an empty one opens it by
    itself."""
    lang = i18n.request_lang(request, user)
    today, year = dates.today(), _year(y)
    writes = db.writes()  # before the snapshot, see memo.Memo.get
    with db.read() as conn:
        c = services.get_calendar_by_path(conn, acct, slug)
        if not services.can_view_calendar(c, user):
            raise NotFoundException()
        if acct is None and c["slug"] != slug:  # renamed or merged into another
            suffix = "/edit" if story is None else ""
            return Redirect(services.calendar_url(c) + suffix, status_code=301)
        services.translate_calendars(conn, [c], lang)
        years = services.calendar_years(conn, c["id"])
        if story is None:
            events = services.translate_events(conn, services.calendar_events(conn, c["id"]), lang)
        else:
            extra["shared"] = services.calendar_year(conn, c["id"], year, lang, writes)
            events = extra["shared"].events
        liked = services.liked_calendar_ids(conn, user, [c["id"]])
        unrev = services.unreviewed_events(conn, [c["id"]]).get(c["id"])
        if story is not None:
            extra |= _browse(conn, user, c, events, story, year == today.year)
        extra["can_add"] = bool(user) and c["owner_id"] == user["id"] and story is not None
        if extra["can_add"]:
            extra["find"], extra["tag"], page = add or ("", "", 1)
            extra["tags"] = [t for t, n in services.tag_counts(conn).items() if n]
            if add or not events:
                extra["found"] = _find_events(
                    conn, user, c, lang, year, extra["find"], extra["tag"], page
                )
        subscribed = bool(user) and c["id"] in {
            f["id"] for f in services.subscribed_calendars(conn, user)
        }
    by_month: dict[int, list[dict]] = {}
    for e in events:
        by_month.setdefault(e["month"], []).append(e)
    return render(
        request, template, user=user, c=c, events=events, by_month=by_month,
        liked=c["id"] in liked, can_edit=services.can_edit_calendar(c, user),
        month_names=dates.MONTH_NAMES,
        noindex=not services.is_listed(c) or bool(story or add) or year != today.year,
        year=year, this_year=today.year, dated=bool(years),
        prev_year=year - 1 if years and years[0] < year else None,
        next_year=year + 1 if years and years[-1] > year else None,
        unreviewed=unrev, subscribed=subscribed,
        can_subscribe=services.can_subscribe_calendar(c, user), content_lang=lang,
        card_url=cards.url(services.calendar_url(c).lstrip("/"), cards.for_calendar(c, lang), lang),
        **extra,
    )  # fmt: skip


@get("/calendar/{slug:str}", sync_to_thread=True)
def official_page(
    request: Request,
    user: NamedDependency[dict | None],
    slug: FromPath[str],
    story: FromQuery[str] = "",
    y: FromQuery[int | None] = None,
) -> Template | Redirect:
    return _calendar_page(request, user, None, slug, "calendar.html.jinja", story, y)


@get("/user/{acct:str}/calendar/{slug:str}", sync_to_thread=True)
def calendar_page(
    request: Request,
    user: NamedDependency[dict | None],
    acct: FromPath[str],
    slug: FromPath[str],
    story: FromQuery[str] = "",
    y: FromQuery[int | None] = None,
    add: FromQuery[str] = "",
    find: FromQuery[str] = "",
    tag: FromQuery[str] = "",
    p: FromQuery[int] = 1,
) -> Template | Redirect:
    """`add=1` opens "Add events" for its owner, with `find`, `tag` and `p` (the page of what it
    found)."""
    return _calendar_page(
        request, user, acct, slug, "calendar.html.jinja", story, y, (find, tag, p) if add else None
    )


@get("/calendars/{calendar_id:int}/find", guards=[require_login], sync_to_thread=True)
def calendar_find(
    request: Request,
    user: NamedDependency[dict | None],
    calendar_id: FromPath[int],
    find: FromQuery[str] = "",
    tag: FromQuery[str] = "",
    y: FromQuery[int | None] = None,
    p: FromQuery[int] = 1,
) -> Template:
    """The list inside "Add events" by itself, for app.js to put in as one types."""
    lang = i18n.request_lang(request, user)
    with db.read() as conn:
        c = services.get_calendar(conn, calendar_id)
        if not c or c["owner_id"] != user["id"]:
            raise NotFoundException()
        found = _find_events(conn, user, c, lang, _year(y), find, tag, p)
    return render(
        request, "_find_events.html.jinja", user=user, found=found, content_lang=lang, noindex=True
    )


def _edit_page(request, user, acct, slug) -> Template | Redirect:
    with db.read() as conn:
        c = services.get_calendar_by_path(conn, acct, slug)
        if not services.can_edit_calendar(c, user):
            raise NotFoundException()
    return _calendar_page(
        request, user, acct, slug, "calendar_edit.html.jinja", countries=services.COUNTRIES
    )


@get("/calendar/{slug:str}/edit", guards=[require_login], sync_to_thread=True)
def official_edit(
    request: Request, user: NamedDependency[dict | None], slug: FromPath[str]
) -> Template | Redirect:
    return _edit_page(request, user, None, slug)


@get("/user/{acct:str}/calendar/{slug:str}/edit", guards=[require_login], sync_to_thread=True)
def calendar_edit(
    request: Request, user: NamedDependency[dict | None], acct: FromPath[str], slug: FromPath[str]
) -> Template | Redirect:
    return _edit_page(request, user, acct, slug)


@post("/calendars/{calendar_id:int}/{action:str}", guards=[require_login], sync_to_thread=True)
def calendar_action(
    request: Request,
    user: NamedDependency[dict | None],
    calendar_id: FromPath[int],
    action: FromPath[str],
    data: Form,
) -> Redirect:
    """Form posts from the calendar pages and the event cards (add to calendar)."""
    fallback = MY_CALENDARS
    try:
        with db.connect() as conn:
            if action == "settings":
                c = services.update_calendar(
                    conn, user, calendar_id, title=data.get("title"), blurb=data.get("blurb"),
                    emoji_=data.get("emoji"), visibility=data.get("visibility", "private"),
                )  # fmt: skip
                flash(request, "Saved.", "success")
                return Redirect(services.calendar_url(c) + "/edit")
            c = services.owned_calendar(conn, user, calendar_id)
            fallback = services.calendar_url(c) + "/edit"
            if action == "add":
                n = services.add_calendar_events(conn, user, calendar_id, _ids(data))
                flash(
                    request,
                    "Added to “{title}”." if n else "Already in there.",
                    "success",
                    title=c["title"],
                )
            elif action == "remove":
                services.remove_calendar_events(conn, user, calendar_id, _ids(data))
                flash(request, "Removed.", "success")
            elif action == "emoji":
                eid = _ids(data)[0] if _ids(data) else 0
                services.set_calendar_emoji(conn, user, calendar_id, eid, data.get("emoji", ""))
                flash(request, "Emoji updated for this calendar.", "success")
            elif action == "delete":
                services.delete_calendar(conn, user, calendar_id)
                flash(request, "Calendar deleted.", "success")
                return Redirect(NEW_CALENDAR)
            elif action == "clone":
                new, skipped = services.clone_calendar(conn, user, calendar_id)
                flash(request, "Copied to your calendars.", "success")
                if skipped:
                    flash(
                        request,
                        ("{n} private event wasn't copied.", "{n} private events weren't copied."),
                        "info",
                        n=skipped,
                    )
                return Redirect(services.calendar_url(new) + "/edit")
            else:
                raise NotFoundException()
    except services.InputError as exc:
        flash(request, exc, "error")
    return Redirect(_back(request, fallback))


@post("/clip", sync_to_thread=True)
def clip(request: Request, user: NamedDependency[dict | None], data: Form) -> Redirect:
    """The Clip button without JavaScript (app.js uses /api/events/<id>/clip): `event_id` goes
    into the calendar last clipped into, or the one named by `calendar_id`, and out with `on=0`.
    Someone with several calendars picks on the event's page which one to take it out of.
    Back to the same place on the page. If the login ran out, the clip happens after it."""
    eid = (_ids(data) or [0])[0]
    on = data.get("on") != "0"
    cid = int(v) if re.fullmatch(r"[0-9]{1,18}", v := data.get("calendar_id", "")) else None
    back = _back(request, MY_CALENDARS).split("#")[0] + (f"#event-{eid}" if eid else "")
    if not user:
        return Redirect(_login_url(back, eid if on else 0))
    try:
        with db.connect() as conn:
            if not on and cid is None:
                mine = services.user_calendars(conn, user["id"])
                e = services.get_event(conn, eid)
                if e and services.clip_choices(conn, user, mine):
                    return Redirect(services.event_url(e) + "#add-to")
            c = services.set_clip(conn, user, eid, on, cid, **clippings_name(request, user))
        if on:
            flash(request, "Clipped to {title}.", "success", title=c["title"])
        elif c:
            flash(request, "Taken out of {title}.", "success", title=c["title"])
    except services.InputError as exc:
        flash(request, exc, "error")
    return Redirect(back)


@post("/calendars/add", guards=[require_login], sync_to_thread=True)
def calendar_add(request: Request, user: NamedDependency[dict | None], data: Form) -> Redirect:
    """Add events to the calendar picked in the form: the one on an event card, the boxes
    ticked on /events (`sel_<id>`), or everything matching the page's filters
    (`all_matching`, with the filter fields repeated in the form)."""
    try:
        cid = int(data.get("calendar_id", ""))
        with db.connect() as conn:
            c = services.owned_calendar(conn, user, cid)
            ids = _ids(data) + [
                int(m[1]) for k in data if (m := re.fullmatch(r"sel_(\d{1,18})", k))
            ]
            if data.get("all_matching") == "1":
                ids = _matching_ids(conn, user, data)
            if not ids:
                raise services.InputError("Select some events first.")
            n = services.add_calendar_events(conn, user, cid, ids)
        same = len(ids) - n
        if n:
            flash(
                request,
                ("Added {n} event to “{title}”.", "Added {n} events to “{title}”."),
                "success",
                n=n,
                title=c["title"],
            )
            if same:
                flash(request, "{n} already in there.", "info", n=same)
        else:
            flash(request, "Already in that calendar.", "success")
    except (ValueError, services.InputError) as exc:
        flash(
            request,
            exc if isinstance(exc, services.InputError) else "Pick a calendar.",
            "error",
        )
    return Redirect(_back(request, MY_CALENDARS))


def _matching_ids(conn, user: dict, data: dict) -> list[int]:
    """Every event the /events page would list for these filters (all pages, not just the
    one on screen)."""
    today = dates.today()
    md = dates.parse_key(data.get("day", "")) if data.get("view") == "day" else None
    events, _ = services.list_events(
        conn,
        user,
        q=data.get("q", ""),
        tag=data.get("tag", ""),
        scope=data.get("country", ""),
        mine=data.get("tab") == "mine",
        month=md[0] if md else 0,
        day=md[1] if md else 0,
        year=today.year,
        limit=services.MAX_CALENDAR_EVENTS + 1,
    )
    return [e["id"] for e in events]


def _ids(data: dict) -> list[int]:
    out = []
    for part in (data.get("event_id") or data.get("ids") or "").replace(",", " ").split():
        if part.isdigit() and len(part) < 18:
            out.append(int(part))
    return out


# ---------------------------------------------------------------------- profiles


@get("/user/{acct:str}", sync_to_thread=True)
def profile(request: Request, user: NamedDependency[dict | None], acct: FromPath[str]) -> Template:
    with db.read() as conn:
        owner = services.get_user_by_acct(conn, acct)
        if not owner or owner["banned"]:
            raise NotFoundException()
        mine = bool(user) and (user["id"] == owner["id"] or services.is_admin(user))
        rows = services.user_calendars(conn, owner["id"], listed_only=not mine)
        if mine:
            rows = [c for c in rows if c["is_public"] or user["id"] == owner["id"]]
        lang = i18n.request_lang(request, user)
        services.translate_calendars(conn, rows, lang)
        covers = services.cover_events(conn, [c["id"] for c in rows])
        liked = services.liked_calendar_ids(conn, user, [c["id"] for c in rows])
        followed = _followed(conn, user)
    return render(
        request, "profile.html.jinja", user=user, owner=owner, calendars=rows, covers=covers,
        liked_calendars=liked, followed=followed, noindex=not rows, content_lang=lang,
    )  # fmt: skip


# -------------------------------------------------------------------- static-ish


# ------------------------------------------------------------------- language

LANG_COOKIE_AGE = 60 * 60 * 24 * 365


@post("/lang", sync_to_thread=True)
def set_language(request: Request, user: NamedDependency[dict | None], data: Form) -> Redirect:
    """The footer picker. Saves the content language to the account when logged in and to a
    cookie either way (so it outlasts a logout), then returns to the page in that language
    (`/lt/...`; English and Automatic go back to the plain URL). An empty or unsupported
    value means Automatic: account setting and cookie are cleared."""
    lang = i18n.normalize_lang(data.get("lang"))
    path = _safe_next(data.get("next"))
    if user:
        with db.connect() as conn:
            services.set_user_lang(conn, user["id"], lang)
    target = i18n.lang_path(lang, path) if lang else path
    response = Redirect(target)
    if lang:
        response.set_cookie(
            Cookie(
                key=i18n.LANG_COOKIE,
                value=lang,
                max_age=LANG_COOKIE_AGE,
                path="/",
                samesite="lax",
                httponly=True,
                secure=settings.base_url.startswith("https://"),
            )
        )
    else:
        response.delete_cookie(i18n.LANG_COOKIE, path="/")
    return response


# ----------------------------------------------------------------- the Android app


@get("/android", sync_to_thread=False)
def android(request: Request, app: FromQuery[str] = "") -> Template | Redirect:
    """What the Android app is and how to add its widget. The app opens `/android?app=1` at
    launch: the first time it shows this page as a welcome, then the front page (a cookie,
    which the app shares with Chrome, remembers it). Without `app` it is the public page,
    with the download link."""
    in_app = bool(app)
    if in_app and request.cookies.get(ANDROID_APP_COOKIE):
        return Redirect("/")
    response = render(
        request, "android.html.jinja", user=_peek(request), in_app=in_app, noindex=in_app
    )
    if in_app:
        response.set_cookie(
            Cookie(
                key=ANDROID_APP_COOKIE,
                value="1",
                max_age=LANG_COOKIE_AGE * 5,
                path="/",
                samesite="lax",
                httponly=True,
                secure=settings.base_url.startswith("https://"),
            )
        )
    return response


@get("/about", sync_to_thread=False)
def about(request: Request) -> Template:
    return render(request, "about.html.jinja", user=_peek(request), tags=services.TAGS)


@get("/terms", sync_to_thread=False)
def terms(request: Request) -> Template:
    from ..config import TERMS_UPDATED

    return render(request, "terms.html.jinja", user=_peek(request), terms_updated=TERMS_UPDATED)


def _peek(request: Request) -> dict | None:
    from ..web import current_user

    return current_user(request)


@get("/claims", sync_to_thread=False)
def claims_form(request: Request, target: FromQuery[str] = "") -> Template:
    return render(
        request, "claims.html.jinja", user=_peek(request), form={"target_url": target}, error=None
    )


@post("/claims", middleware=write_rate_limit, sync_to_thread=True)
def claims_submit(
    request: Request, user: NamedDependency[dict | None], data: Form
) -> Response | Template:
    from ..web import client_ip

    try:
        with db.connect() as conn:
            services.submit_claim(conn, data, client_ip(request), user)
    except services.InputError as exc:
        return render(
            request, "claims.html.jinja", status_code=400, user=user, form=data, error=exc
        )
    return render(request, "claims_thanks.html.jinja", user=user)


router = Router(
    path="/",
    route_handlers=[
        index, today, month_page, library, event_new, event_create, event_page,
        event_edit, event_update, event_action, calendars, pebble_link, pebble_link_confirm,
        clip, my_watches, watch_remove, my_tokens, token_create, token_revoke, mytoday,
        mytoday_subscribe, mine, calendar_find, my_calendars_moved, calendar_create,
        official_page, calendar_page, official_edit, calendar_edit, calendar_add,
        calendar_action, profile,
        set_language, android, about, terms, claims_form, claims_submit, day_page,
    ],
)  # fmt: skip
