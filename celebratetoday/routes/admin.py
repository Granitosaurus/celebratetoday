"""Admin area: event library and calendar listing review queues, claims inbox, takedowns.

Guarded by `require_admin` (a 404 for everyone else). Admins are set in the
database with `ct admin grant user@instance`.
"""

from __future__ import annotations

import re
from typing import Annotated

from litestar import Request, Router, get, post
from litestar.di import NamedDependency
from litestar.enums import RequestEncodingType
from litestar.params import Body, FromPath, FromQuery
from litestar.response import Redirect, Template

from .. import db, i18n, services
from ..config import LANGUAGES
from ..web import flash, render, require_admin

Form = Annotated[dict[str, str], Body(media_type=RequestEncodingType.URL_ENCODED)]


@get("/", sync_to_thread=True)
def dashboard(
    request: Request, user: NamedDependency[dict | None], claims: FromQuery[str] = "open"
) -> Template:
    with db.read() as conn:
        queue = [
            {**e, "dates": services.event_dates(conn, e), "sources": services.links_of(e)}
            for e in services.review_queue(conn)
        ]
        listings = services.listing_queue(conn)
        unreviewed = services.unreviewed_events(conn, [c["id"] for c in listings])
        covers = services.cover_events(conn, [c["id"] for c in listings])
        claim_rows = services.list_claims(conn, None if claims == "all" else claims)
        stats = services.stats(conn)
    return render(
        request,
        "admin.html.jinja",
        user=user,
        queue=queue,
        listings=listings,
        unreviewed=unreviewed,
        covers=covers,
        claims=claim_rows,
        claims_filter=claims,
        stats=stats,
    )


@post("/review", sync_to_thread=True)
def review_bulk(request: Request, user: NamedDependency[dict | None], data: Form) -> Redirect:
    """The queue's ticked cards, each sent as an `event_<id>` field."""
    decision = data.get("decision")
    ids = [int(m[1]) for k in data if (m := re.fullmatch(r"event_(\d{1,18})", k))]
    if decision not in ("approve", "reject") or not ids:
        flash(request, "Select at least one event first.", "error")
        return Redirect("/admin")
    done = skipped = 0
    with db.connect() as conn:
        for eid in dict.fromkeys(ids):
            e = services.get_event(conn, eid)
            if not e or e["status"] != "pending":
                skipped += 1
                continue
            try:
                services.review_event(conn, user, eid, decision == "approve", data.get("note", ""))
                done += 1
            except services.InputError:
                skipped += 1
    word = "approved" if decision == "approve" else "rejected"
    extra = f" {skipped} skipped (no longer waiting, or already in the library)." if skipped else ""
    flash(request, f"{done} event{'' if done == 1 else 's'} {word}.{extra}", "success")
    return Redirect("/admin")


@post("/events/{event_id:int}/{action:str}", sync_to_thread=True)
def event_action(
    request: Request,
    user: NamedDependency[dict | None],
    event_id: FromPath[int],
    action: FromPath[str],
    data: Form,
) -> Redirect:
    try:
        with db.connect() as conn:
            if action in ("approve", "reject"):
                services.review_event(
                    conn, user, event_id, action == "approve", data.get("note", "")
                )
            elif action in ("hide", "unhide"):
                services.set_event_hidden(conn, event_id, action == "hide")
            elif action == "delete":
                services.delete_event(conn, user, event_id)
            else:
                flash(request, "Unknown action.", "error")
                return Redirect("/admin")
    except services.InputError as exc:
        flash(request, exc, "error")
        return Redirect("/admin")
    flash(request, f"Event #{event_id}: {action} done.", "success")
    return Redirect(request.headers.get("referer") or "/admin")


@post("/calendars/{calendar_id:int}/{action:str}", sync_to_thread=True)
def calendar_action(
    request: Request,
    user: NamedDependency[dict | None],
    calendar_id: FromPath[int],
    action: FromPath[str],
) -> Redirect:
    if action not in ("hide", "unhide"):
        flash(request, "Unknown action.", "error")
        return Redirect("/admin")
    with db.connect() as conn:
        services.set_calendar_hidden(conn, calendar_id, action == "hide")
    flash(request, f"Calendar #{calendar_id}: {action} done.", "success")
    return Redirect(request.headers.get("referer") or "/admin")


@post("/listings/{calendar_id:int}", sync_to_thread=True)
def listing_review(
    request: Request, user: NamedDependency[dict | None], calendar_id: FromPath[int], data: Form
) -> Redirect:
    """Approve or decline a public calendar's request to appear in the directory and profiles."""
    approve = data.get("decision") == "approve"
    try:
        with db.connect() as conn:
            services.review_listing(conn, user, calendar_id, approve, data.get("note", ""))
        flash(request, f"Calendar #{calendar_id} {'listed' if approve else 'declined'}.", "success")
    except services.InputError as exc:
        flash(request, exc, "error")
    return Redirect("/admin#listings")


@get("/translations", sync_to_thread=True)
def translations(
    request: Request, user: NamedDependency[dict | None], lang: FromQuery[str] = ""
) -> Template:
    """Translation proposals on site-owned events and calendars and on library events. The
    review buttons post to `/translations/review`, which owners use too."""
    code = i18n.normalize_lang(lang) or ""
    with db.read() as conn:
        queue = services.translation_queue(conn, user, as_admin=True, lang=code or None)
        counts = services.translation_queue_count(conn, user, as_admin=True)
    return render(
        request,
        "admin_translations.html.jinja",
        user=user,
        queue=queue,
        counts=counts,
        lang=code,
        languages=LANGUAGES,
    )


@post("/claims/{claim_id:int}", sync_to_thread=True)
def claim_update(
    request: Request, user: NamedDependency[dict | None], claim_id: FromPath[int], data: Form
) -> Redirect:
    try:
        with db.connect() as conn:
            services.resolve_claim(conn, claim_id, data.get("status", ""), data.get("note", ""))
        flash(request, f"Claim #{claim_id} updated.", "success")
    except services.InputError as exc:
        flash(request, exc, "error")
    return Redirect("/admin#claims")


router = Router(
    path="/admin",
    guards=[require_admin],
    route_handlers=[
        dashboard,
        review_bulk,
        event_action,
        calendar_action,
        listing_review,
        translations,
        claim_update,
    ],
)
