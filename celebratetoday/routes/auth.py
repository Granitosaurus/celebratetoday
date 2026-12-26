"""Login with Mastodon (OAuth 2 with dynamic app registration) or Bluesky (atproto OAuth)."""

from __future__ import annotations

import re
import secrets
from typing import Annotated
from urllib.parse import urlencode, urlsplit

from litestar import Request, Router, get, post
from litestar.di import NamedDependency
from litestar.enums import RequestEncodingType
from litestar.params import Body, FromQuery, QueryParameter
from litestar.response import Redirect, Template

from .. import bluesky, db, i18n, mastodon, services
from ..web import clippings_name, flash, render, write_rate_limit

Form = Annotated[dict[str, str], Body(media_type=RequestEncodingType.URL_ENCODED)]


def _safe_next(value: str | None) -> str:
    """Only allow local, absolute paths as post-login destinations."""
    if not value or not value.startswith("/") or len(value) > 500:
        return "/"
    if any(c in value for c in "\\\r\n\t") or any(ord(c) < 32 for c in value):
        return "/"
    parts = urlsplit(value)
    if parts.scheme or parts.netloc or value.startswith("//"):
        return "/"
    return value


def _clip_id(value: str | None) -> int:
    """The event a visitor pressed Clip on before logging in, or 0."""
    return int(value) if value and re.fullmatch(r"[0-9]{1,18}", value) else 0


def _login_url(next_url: str, clip: int) -> str:
    """The login form again, after a failed start: still knows where to go and what to clip."""
    return "/auth/login?" + urlencode({"next": next_url} | ({"clip": clip} if clip else {}))


@get("/login", sync_to_thread=True)
def login_form(
    request: Request,
    user: NamedDependency[dict | None],
    next: FromQuery[str | None] = None,
    clip: FromQuery[str | None] = None,
) -> Template | Redirect:
    """`clip` is an event to put into Clippings once logged in. Only a finished login does it
    (`_log_in`): a link to this page must not change anything for someone already logged in."""
    if user:
        return Redirect(_safe_next(next))
    event = None
    if eid := _clip_id(clip):
        with db.read() as conn:
            event = services.get_event(conn, eid)
            if event and services.can_view_event(conn, event, None):
                services.translate_events(conn, [event], i18n.request_lang(request, None))
            else:
                event = None
    return render(
        request,
        "login.html.jinja",
        user=user,
        next=_safe_next(next),
        clip_event=event,
        last_instance=request.session.get("last_instance", ""),
        last_handle=request.session.get("last_handle", ""),
    )


def _log_in(request: Request, user: dict, next_url: str | None, clip: int = 0) -> Redirect:
    if user["banned"]:
        flash(request, "This account is not allowed to use celebratetoday.app.", "error")
        return Redirect("/")
    request.session["user_id"] = user["id"]
    flash(request, "Welcome, {name}!", "success", name=user["display_name"])
    if clip:
        try:
            with db.connect() as conn:
                c = services.set_clip(conn, user, clip, True, **clippings_name(request, user))
            flash(request, "Clipped to {title}.", "success", title=c["title"])
        except services.InputError as exc:
            flash(request, exc, "error")
    return Redirect(_safe_next(next_url))


def _expired(request: Request) -> Redirect:
    flash(request, "Login was cancelled or the login link expired. Please try again.", "error")
    return Redirect("/auth/login")


@post("/login", sync_to_thread=True, middleware=write_rate_limit)
def login_start(request: Request, data: Form) -> Redirect:
    next_url, clip = _safe_next(data.get("next")), _clip_id(data.get("clip"))
    try:
        instance = mastodon.normalize_instance(data.get("instance", ""))
        app = mastodon.get_or_register_app(instance)
    except mastodon.MastodonError as exc:
        flash(request, exc, "error")
        return Redirect(_login_url(next_url, clip))
    state = secrets.token_urlsafe(24)
    request.session["oauth"] = {
        "state": state,
        "instance": instance,
        "next": next_url,
        "clip": clip,
    }
    request.session["last_instance"] = instance
    return Redirect(mastodon.authorize_url(app, state))


@get("/callback", sync_to_thread=True, middleware=write_rate_limit)
def login_callback(
    request: Request,
    code: FromQuery[str | None] = None,
    oauth_state: Annotated[str | None, QueryParameter(name="state")] = None,
    error: FromQuery[str | None] = None,
) -> Redirect:
    pending = request.session.pop("oauth", None)
    if (
        error
        or not pending
        or not code
        or not oauth_state
        or not secrets.compare_digest(oauth_state.encode(), pending["state"].encode())
    ):
        return _expired(request)
    instance = pending["instance"]
    try:
        app = mastodon.get_or_register_app(instance)
        token = mastodon.exchange_code(app, code)
        account = mastodon.verify_credentials(instance, token)
        # The token has served its only purpose (reading the profile): revoke it
        # and never store it, so the database and backups hold nothing usable.
        mastodon.revoke_token(app, token)
        with db.connect() as conn:
            user = services.upsert_user(conn, instance, account)
    except mastodon.MastodonError as exc:
        flash(request, exc, "error")
        return Redirect("/auth/login")
    return _log_in(request, user, pending.get("next"), pending.get("clip", 0))


@post("/bluesky", sync_to_thread=True, middleware=write_rate_limit)
def bluesky_start(request: Request, data: Form) -> Redirect:
    next_url, clip = _safe_next(data.get("next")), _clip_id(data.get("clip"))
    try:
        handle = bluesky.normalize_handle(data.get("handle", ""))
        authorize_url, pending = bluesky.start(handle)
    except bluesky.BlueskyError as exc:
        flash(request, exc, "error")
        return Redirect(_login_url(next_url, clip))
    request.session["bluesky"] = {**pending, "next": next_url, "clip": clip}
    request.session["last_handle"] = handle
    return Redirect(authorize_url)


@get("/bluesky/callback", sync_to_thread=True, middleware=write_rate_limit)
def bluesky_callback(
    request: Request,
    code: FromQuery[str | None] = None,
    oauth_state: Annotated[str | None, QueryParameter(name="state")] = None,
    iss: FromQuery[str | None] = None,
    error: FromQuery[str | None] = None,
) -> Redirect:
    pending = request.session.pop("bluesky", None)
    if (
        error
        or not pending
        or not code
        or not oauth_state
        or not secrets.compare_digest(oauth_state.encode(), pending["state"].encode())
        or iss != pending["issuer"]
    ):
        return _expired(request)
    try:
        account = bluesky.finish(pending, code)
    except bluesky.BlueskyError as exc:
        flash(request, exc, "error")
        return Redirect("/auth/login")
    with db.connect() as conn:
        user = services.upsert_user(conn, bluesky.INSTANCE, account)
    return _log_in(request, user, pending.get("next"), pending.get("clip", 0))


@post("/logout", sync_to_thread=True)
def logout(request: Request) -> Redirect:
    request.session.pop("user_id", None)
    flash(request, "Logged out.", "info")
    return Redirect("/")


router = Router(
    path="/auth",
    route_handlers=[
        login_form,
        login_start,
        login_callback,
        bluesky_start,
        bluesky_callback,
        logout,
    ],
)
