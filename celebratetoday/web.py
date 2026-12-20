"""Shared helpers for route handlers: current user, guards, flash messages, rendering."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from litestar import Request
from litestar.connection import ASGIConnection
from litestar.exceptions import NotAuthorizedException, NotFoundException
from litestar.handlers.base import BaseRouteHandler
from litestar.middleware.rate_limit import RateLimitConfig
from litestar.response import Template

from . import db, i18n, services, ui
from .config import (
    LANGUAGES,
    REPO_URL,
    SITE_NAME,
    SOCIAL_HANDLE,
    SOCIAL_URL,
    SOURCE_LANG,
    settings,
)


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


def flash(request: Request, message: str, kind: str = "info") -> None:
    request.session.setdefault("flash", []).append({"message": message, "kind": kind})


def _asset_version() -> str:
    """Release version plus the newest static file's mtime, so edited CSS/JS isn't served stale."""
    static = Path(__file__).parent / "static"
    try:
        newest = max(f.stat().st_mtime_ns for f in static.iterdir() if f.is_file())
    except (OSError, ValueError):
        return settings.version
    return f"{settings.version}-{newest // 10**9:x}"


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


def render(request: Request, template: str, status_code: int = 200, **context: Any) -> Template:
    flashes = request.session.pop("flash", []) if "session" in request.scope else []
    context.setdefault("user", None)
    lang_context = _language_context(request, context)
    headers = lang_context.pop("headers")
    context.setdefault("content_lang", SOURCE_LANG)
    # The interface language: the content language where this page's text is translated.
    context["ui_lang"] = ui.page_lang(context["content_lang"], template)
    return Template(
        template,
        status_code=status_code,
        headers=headers or None,
        context={
            "site_name": SITE_NAME,
            "repo_url": REPO_URL,
            "social_handle": SOCIAL_HANDLE,
            "social_url": SOCIAL_URL,
            "base_url": settings.base_url,
            "version": _asset_version(),
            "flashes": flashes,
            "is_admin": services.is_admin(context.get("user")),
            "path": request.url.path,
            "url_lang": i18n.url_lang(request),
            **lang_context,
            **context,
        },
    )
