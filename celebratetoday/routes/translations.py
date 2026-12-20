"""Translation proposals (phase 4 of the i18n roadmap): the propose form on any event or
calendar a signed-in person can see, the owner's review page, and the review action that
the owner page and the admin page (`/admin/translations`) both post to.

The rules (who reviews, auto-approval, limits) live in `services`, section "translation
proposals", so the MCP tools can call the same functions.
"""

from __future__ import annotations

import re
from typing import Annotated
from urllib.parse import urlencode

from litestar import Request, Router, get, post
from litestar.di import NamedDependency
from litestar.enums import RequestEncodingType
from litestar.exceptions import NotFoundException
from litestar.params import Body, FromPath, FromQuery
from litestar.response import Redirect, Template

from .. import db, i18n, services
from ..config import LANGUAGES, settings
from ..web import flash, render, require_login, write_rate_limit

Form = Annotated[dict[str, str], Body(media_type=RequestEncodingType.URL_ENCODED)]


def _target_or_404(conn, kind: str, target_id: int, user: dict | None) -> dict:
    target = services.translation_target(conn, kind, target_id)
    if not services.can_propose_translation(conn, kind, target, user):
        raise NotFoundException()
    return target


def _target_url(kind: str, target: dict) -> str:
    return services.event_url(target) if kind == "event" else services.calendar_url(target)


def _form_url(kind: str, target_id: int, lang: str = "") -> str:
    return f"/translate/{kind}/{target_id}" + (f"?{urlencode({'lang': lang})}" if lang else "")


def _back(request: Request, fallback: str) -> str:
    ref = request.headers.get("referer", "")
    base = settings.base_url
    return ref[len(base) :] if ref.startswith(base + "/") else fallback


@get("/translate/{kind:str}/{target_id:int}", guards=[require_login], sync_to_thread=True)
def propose_form(
    request: Request,
    user: NamedDependency[dict | None],
    kind: FromPath[str],
    target_id: FromPath[int],
    lang: FromQuery[str] = "",
) -> Template:
    if kind not in services.TRANSLATABLE:
        raise NotFoundException()
    with db.read() as conn:
        target = _target_or_404(conn, kind, target_id, user)
        code = i18n.normalize_lang(lang) or ""
        if code == target["source_lang"]:
            code = ""
        existing = (
            services.target_translations(conn, kind, target["id"], code, user["id"]) if code else {}
        )
        have = services.translation_langs(conn, kind, target["id"])
    fields = [
        {
            "name": f,
            "source": target[f],
            "max": services.TRANSLATION_MAX[f],
            "long": f in ("description", "blurb"),
            **existing.get(f, {"approved": "", "machine": "", "mine": []}),
        }
        for f in services.TRANSLATABLE[kind]
        if target[f]
    ]
    return render(
        request,
        "translate.html.jinja",
        user=user,
        kind=kind,
        target=target,
        target_url=_target_url(kind, target),
        lang=code,
        languages={c: v for c, v in LANGUAGES.items() if c != target["source_lang"]},
        languages_all=LANGUAGES,
        have=have,
        fields=fields,
        auto=services.auto_approves_translation(target, kind, user),
        reviewer=services.translation_reviewer(target, kind),
        noindex=True,
    )


@post(
    "/translate/{kind:str}/{target_id:int}",
    guards=[require_login],
    middleware=write_rate_limit,
    sync_to_thread=True,
)
def propose_submit(
    request: Request,
    user: NamedDependency[dict | None],
    kind: FromPath[str],
    target_id: FromPath[int],
    data: Form,
) -> Redirect:
    if kind not in services.TRANSLATABLE:
        raise NotFoundException()
    code = i18n.normalize_lang(data.get("lang")) or ""
    # Only what the person changed: the form starts from the text shown now.
    texts = {
        f: data[f]
        for f in services.TRANSLATABLE[kind]
        if (data.get(f) or "").strip()
        and (data.get(f) or "").strip() != (data.get(f"was_{f}") or "").strip()
    }
    if not texts:
        flash(request, "Nothing changed, so there was nothing to send.", "info")
        return Redirect(_form_url(kind, target_id, code))
    try:
        with db.connect() as conn:
            _target_or_404(conn, kind, target_id, user)
            rows = services.propose_translation(
                conn, user, kind=kind, target_id=target_id, lang=code, texts=texts
            )
    except services.InputError as exc:
        flash(request, exc, "error")
        return Redirect(_form_url(kind, target_id, code))
    if all(r["status"] == "approved" for r in rows):
        flash(request, "Saved. The translation shows now.", "success")
    else:
        flash(request, "Thanks! Your translation waits for review.", "success")
    return Redirect(_form_url(kind, target_id, code))


@get("/my/translations", guards=[require_login], sync_to_thread=True)
def my_translations(request: Request, user: NamedDependency[dict | None]) -> Template:
    with db.read() as conn:
        queue = services.translation_queue(conn, user)
        mine = services.my_proposals(conn, user)
    return render(
        request,
        "my_translations.html.jinja",
        user=user,
        queue=queue,
        mine=mine,
        languages=LANGUAGES,
    )


@post("/translations/review", guards=[require_login], sync_to_thread=True)
def review(request: Request, user: NamedDependency[dict | None], data: Form) -> Redirect:
    """Approve or reject proposals. `decision` is approve|reject for every ticked `t_<id>`,
    or approve:<id> / reject:<id> for one. `text_<id>` carries the reviewer's correction."""
    back = _back(request, "/my/translations")
    decision, _, one = (data.get("decision") or "").partition(":")
    if one:
        ids = [int(one)] if one.isdigit() else []
    else:
        ids = [int(m[1]) for k in data if (m := re.fullmatch(r"t_(\d{1,18})", k))]
    if decision not in ("approve", "reject") or not ids:
        flash(request, "Select at least one translation first.", "error")
        return Redirect(back)
    done = skipped = 0
    with db.connect() as conn:
        for tid in dict.fromkeys(ids):
            text = data.get(f"text_{tid}")
            try:
                services.review_translation(
                    conn, user, tid, decision == "approve", text if text is not None else None
                )
                done += 1
            except services.InputError:
                skipped += 1
    if decision == "approve":
        done_message = ("{n} translation approved.", "{n} translations approved.")
    else:
        done_message = ("{n} translation declined.", "{n} translations declined.")
    flash(request, done_message, "success", n=done)
    if skipped:
        flash(request, "{n} skipped (already reviewed, or not yours to review).", "info", n=skipped)
    return Redirect(back)


@post("/translations/{translation_id:int}/withdraw", guards=[require_login], sync_to_thread=True)
def withdraw(
    request: Request, user: NamedDependency[dict | None], translation_id: FromPath[int]
) -> Redirect:
    try:
        with db.connect() as conn:
            services.withdraw_translation(conn, user, translation_id)
        flash(request, "Withdrawn.", "success")
    except services.InputError as exc:
        flash(request, exc, "error")
    return Redirect(_back(request, "/my/translations"))


router = Router(
    path="/",
    route_handlers=[propose_form, propose_submit, my_translations, review, withdraw],
)
