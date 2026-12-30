"""Shared helpers for route handlers: current user, guards, flash messages, rendering."""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlencode

from litestar import Request
from litestar.connection import ASGIConnection
from litestar.enums import MediaType
from litestar.exceptions import NotAuthorizedException, NotFoundException
from litestar.handlers.base import BaseRouteHandler
from litestar.middleware.rate_limit import RateLimitConfig
from litestar.response import Response, Template

from . import cards, dates, db, i18n, services, ui
from .config import (
    ANDROID_APP_COOKIE,
    ANDROID_URL,
    LANGUAGES,
    PEBBLE_URL,
    REPO_URL,
    SITE_NAME,
    SOCIAL_HANDLE,
    SOCIAL_URL,
    SOURCE_LANG,
    settings,
)

OG_LOCALES = {"en": "en_US", "lt": "lt_LT", "th": "th_TH"}  # og:locale wants a territory


def client_ip(request: Request) -> str:
    # uvicorn runs with proxy_headers=True and only trusts X-Forwarded-For from
    # CT_TRUSTED_PROXIES, so this is the real client when behind the tunnel.
    return request.client.host if request.client else "unknown"


def _client_key(request: Request) -> str:
    return f"{request.url.path}:{client_ip(request)}"


def _throttled(request: Request) -> bool:
    """Rate-limit everyone except logged-in admins (who bulk-seed the library)."""
    return not services.is_admin(current_user(request))


# Attach with `middleware=write_rate_limit` on handlers that do outbound
# requests, store files or create rows for anyone who asks.
write_rate_limit = (
    [
        RateLimitConfig(
            rate_limit=("minute", settings.rate_limit),
            identifier_for_request=_client_key,
            check_throttle_handler=_throttled,
        ).middleware
    ]
    if settings.rate_limit > 0
    else []
)


def current_user(request: Request) -> dict | None:
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    with db.read() as conn:
        user = services.get_user(conn, int(user_id))
    if user is None or user["banned"]:
        request.session.pop("user_id", None)
        return None
    return user


def require_login(connection: ASGIConnection, _: BaseRouteHandler) -> None:
    if not connection.session.get("user_id"):
        raise NotAuthorizedException("Please log in first.")


def require_admin(connection: ASGIConnection, _: BaseRouteHandler) -> None:
    """Guard: 404 (not 403) for non-admins, so the admin area isn't advertised."""
    user_id = connection.session.get("user_id")
    if not user_id:
        raise NotFoundException()
    with db.read() as conn:
        user = services.get_user(conn, int(user_id))
    if not services.is_admin(user):
        raise NotFoundException()


def flash(request: Request, message, kind: str = "info", **params) -> None:
    """Queue a message for the next page.

    `message` is English text whose `{placeholders}` take `params`; an `InputError` (its own
    template and params); or a `(one, other)` pair of English forms for a plural, the count
    being `params["n"]`. The session keeps the English sentence and the template with its
    params; `render` shows it in the language of the page it lands on (`ui.tr`), so the
    string can be looked up in the catalog without its values spliced in."""
    if isinstance(message, services.InputError):
        key, params, english = message.template, message.params, str(message)
    elif isinstance(message, tuple):
        key = list(message)
        english = (message[0] if params["n"] == 1 else message[1]).format(**params)
    elif isinstance(message, Exception):  # some other error: its text, as it is
        key, english = None, str(message)
    else:
        key, english = message, (message.format(**params) if params else message)
    entry: dict = {"message": english, "kind": kind, "key": key}
    if params:
        entry["params"] = params
    request.session.setdefault("flash", []).append(entry)


def clippings_name(request: Request, user: dict) -> dict[str, str]:
    """What to call the calendar a first clip makes (`services.set_clip`): "Clippings" in the
    visitor's language where the catalog has it, and the language that is."""
    lang = i18n.request_lang(request, user)
    if not isinstance(ui.catalog(lang).get("Clippings"), str):
        lang = SOURCE_LANG
    return {"title": ui.tr(lang, "Clippings"), "lang": lang}


def _shown_message(entry: dict, lang: str) -> dict:
    """A queued flash message in `lang` (English if the catalog has nothing or it is an old
    session without a template)."""
    key, params = entry.get("key"), entry.get("params", {})
    if key is None:
        return entry
    if isinstance(key, list):
        text = ui.trn(lang, key[0], key[1], params["n"], **params)
    else:
        text = ui.tr(lang, key, **params)
    return {**entry, "message": text}


LANG_CACHE_SECONDS = 300
_lang_cache: dict[str, tuple[float, set[str]]] = {}


def translated_langs() -> set[str]:
    """`services.translated_langs`, re-read every few minutes (per database, for tests)."""
    key = str(settings.data_dir)
    hit = _lang_cache.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < LANG_CACHE_SECONDS:
        return hit[1]
    with db.read() as conn:
        langs = services.translated_langs(conn)
    _lang_cache.clear()
    _lang_cache[key] = (now, langs)
    return langs


def clear_lang_cache() -> None:
    _lang_cache.clear()
    _counts_cache.clear()


_counts_cache: dict[str, tuple[float, dict[str, int]]] = {}


def site_counts() -> dict[str, int]:
    """`services.site_counts` for the masthead, re-read every few minutes (per database)."""
    key = str(settings.data_dir)
    hit = _counts_cache.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < LANG_CACHE_SECONDS:
        return hit[1]
    with db.read() as conn:
        counts = services.site_counts(conn)
    _counts_cache.clear()
    _counts_cache[key] = (now, counts)
    return counts


def almanac() -> dict[str, int]:
    """Where today sits in the year, for the masthead's ears."""
    today = dates.today()
    total = 366 if dates.is_leap(today.year) else 365
    doy = dates.day_of_year(today.month, today.day, today.year)
    return {"doy": doy, "days_in_year": total, "days_left": total - doy, "year": today.year}


def _language_context(request: Request, context: dict[str, Any]) -> dict[str, Any]:
    """The footer picker, and for pages with translated content (handlers pass
    `content_lang`) the canonical URL, hreflang alternates and indexing.

    A page in language X has its canonical URL under /X/ (English: no prefix). hreflang
    lists English, x-default (both the plain URL) and each language that has any shown
    translation; a language without one yet is the English page again, so its URLs stay
    `noindex` and out of hreflang until the batch fills it."""
    path = request.url.path
    user = context.get("user")
    choice = (user or {}).get("lang") or request.cookies.get(i18n.LANG_COOKIE)
    query = [(k, v) for k, v in request.query_params.multi_items() if k != "lang"]
    auto = i18n.parse_accept_language(request.headers.get("accept-language")) or SOURCE_LANG
    extra: dict[str, Any] = {
        "picker_languages": [(code, name) for code, (name, _) in LANGUAGES.items()],
        "lang_choice": i18n.normalize_lang(choice) or "",
        # the language this request is in, for the header button: the URL's or ?lang=, else
        # the saved choice, else what the browser asks for
        "lang_current": i18n.explicit_lang(request) or i18n.normalize_lang(choice) or auto,
        "lang_auto_name": LANGUAGES[auto][0],
        "lang_next": path + (f"?{urlencode(query)}" if query else ""),
        "canonical_path": path,
        "alternates": [],
        "headers": {},
    }
    if "content_lang" not in context:
        return extra
    lang = context["content_lang"]
    extra["canonical_path"] = i18n.lang_path(lang, path)
    if i18n.explicit_lang(request) is None:
        # the plain URL's language comes from the account, the cookie or Accept-Language
        extra["headers"]["vary"] = "Accept-Language, Cookie"
    shown = translated_langs()
    if lang != SOURCE_LANG and lang not in shown:
        context["noindex"] = True
    if shown and not context.get("noindex"):
        base = settings.base_url
        extra["alternates"] = (
            [(SOURCE_LANG, base + path)]
            + [(code, base + i18n.lang_path(code, path)) for code in LANGUAGES if code in shown]
            + [("x-default", base + path)]
        )
    return extra


class _Page(Template):
    """A template rendered as soon as it is made, in the handler's thread. Litestar renders a
    `Template` on the event loop, where a large page holds up every other request."""

    def __init__(self, request: Request, template: str, **kwargs: Any) -> None:
        super().__init__(template, media_type=MediaType.HTML, **kwargs)
        page = request.app.template_engine.get_template(template)
        self.content = page.render(**self.create_template_context(request))

    to_asgi_response = Response.to_asgi_response


def render(request: Request, template: str, status_code: int = 200, **context: Any) -> Template:
    flashes = request.session.pop("flash", []) if "session" in request.scope else []
    context.setdefault("user", None)
    lang_context = _language_context(request, context)
    headers = lang_context.pop("headers")
    # The interface language: the language of this request (a page with content passes it as
    # `content_lang`) where this page's text is translated. Pages without content (login,
    # forms) still follow the visitor's language.
    wanted = context.get("content_lang") or i18n.request_lang(request, context.get("user"))
    context.setdefault("content_lang", SOURCE_LANG)
    context["ui_lang"] = ui.page_lang(wanted, template)
    flashes = [_shown_message(f, context["ui_lang"]) for f in flashes]
    error = context.get("error")  # a form page's validation message
    if isinstance(error, services.InputError):
        context["error"] = ui.tr(context["ui_lang"], error.template, **error.params)
    elif isinstance(error, str):
        context["error"] = ui.tr(context["ui_lang"], error)
    return _Page(
        request,
        template,
        status_code=status_code,
        # Every page holds the visitor's CSRF token and login, so only their browser may keep it,
        # and it must ask again. An error may be gone a minute later (Cloudflare keeps 404s of
        # image paths unless told not to).
        headers={
            "cache-control": "no-store" if status_code >= 400 else "private, no-cache",
            **headers,
        },
        context={
            "site_name": SITE_NAME,
            "repo_url": REPO_URL,
            "android_url": ANDROID_URL,
            "in_android_app": bool(request.cookies.get(ANDROID_APP_COOKIE)),
            "almanac": almanac(),
            "site_counts": site_counts(),
            "pebble_url": PEBBLE_URL,
            "social_handle": SOCIAL_HANDLE,
            "social_url": SOCIAL_URL,
            "base_url": settings.base_url,
            # Link previews (base.html.jinja). A page with a card of its own passes `card_url`;
            # `share_path` is for a page whose link differs from its canonical URL.
            "card_url": cards.url("site", cards.site()),
            "og_locale": OG_LOCALES.get(context["content_lang"], context["content_lang"]),
            "version": settings.version,
            "flashes": flashes,
            "is_admin": services.is_admin(context.get("user")),
            "path": request.url.path,
            "url_lang": i18n.url_lang(request),
            **lang_context,
            **context,
        },
    )
