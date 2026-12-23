"""Content languages: the supported list, normalizing a language tag, and picking one per request.

Only event and calendar *content* is translated (names, facts, titles, blurbs); the site's
own UI stays English and browser translation covers it, so there is no gettext here.
The translations themselves live in the `translations` table (see `services`, "translations").
"""

from __future__ import annotations

import re

from jinja2 import pass_context
from litestar import Request
from markupsafe import Markup

from .config import LANGUAGES, SOURCE_LANG

__all__ = [
    "LANGUAGES",
    "LANG_COOKIE",
    "SOURCE_LANG",
    "explicit_lang",
    "install_url_prefix",
    "lang_path",
    "normalize_lang",
    "parse_accept_language",
    "preferred_lang",
    "request_lang",
    "tier",
]

_BY_LOWER = {code.lower(): code for code in LANGUAGES}
_TAG_RE = re.compile(r"^[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{1,8})*$")
# Chinese tags that mean Simplified script; Traditional ones (zh-TW, zh-HK, zh-Hant) are
# deliberately not mapped, so they fall back to the source text instead of the wrong script.
_SIMPLIFIED = {"zh", "zh-cn", "zh-sg", "zh-my", "zh-hans"}


def normalize_lang(value: object) -> str | None:
    """A supported language code for `value`, or None.

    Case and `_` vs `-` don't matter. `zh`, `zh-CN`, `zh-Hans-*` mean `zh-Hans`; other
    region or script subtags fall back to the primary language (`pt-BR` -> `pt`,
    `en-GB` -> `en`). Anything unsupported or malformed is None, never an error, because
    clients pass whatever the phone or watch is set to.
    """
    if not isinstance(value, str):
        return None
    tag = value.strip().replace("_", "-")
    if not tag or len(tag) > 35 or not _TAG_RE.match(tag):
        return None
    low = tag.lower()
    if low in _BY_LOWER:
        return _BY_LOWER[low]
    primary = low.split("-", 1)[0]
    if primary == "zh":
        parts = low.split("-")
        if low in _SIMPLIFIED or (len(parts) > 1 and parts[1] == "hans"):
            return "zh-Hans" if "zh-Hans" in LANGUAGES else None
        return None
    return _BY_LOWER.get(primary)


def tier(code: str) -> int:
    """0 for the source language, 1 or 2 for the translated ones (see config.LANGUAGES)."""
    return LANGUAGES[code][1]


# ----------------------------------------------------------------- picking one per request

LANG_COOKIE = "lang"  # set by the footer picker (POST /lang)
URL_LANG = "ct.url_lang"  # scope key: the language of a /lt/... URL prefix, see install_url_prefix
_ACCEPT_MAX_PARTS = 20


def parse_accept_language(header: str | None) -> str | None:
    """The supported language an Accept-Language header prefers most, or None.

    Highest q wins, ties go to the earlier entry, `q=0` and `*` never match. English counts
    like any other language, so `en-US, lt;q=0.8` is English."""
    best, best_q = None, 0.0
    for part in (header or "").split(",")[:_ACCEPT_MAX_PARTS]:
        tag, _, params = part.strip().partition(";")
        q = 1.0
        for param in params.split(";"):
            key, _, value = param.strip().partition("=")
            if key.strip().lower() == "q":
                try:
                    q = float(value)
                except ValueError:
                    q = 0.0
        code = normalize_lang(tag)
        if code and q > best_q:
            best, best_q = code, q
    return best


def url_lang(request: Request) -> str | None:
    """The language of the URL prefix this request came in on (`/lt/e/x` -> `lt`), or None."""
    return request.scope.get(URL_LANG)


def explicit_lang(request: Request) -> str | None:
    """The language the URL itself asks for: `?lang=` first, then a `/lt/...` prefix."""
    return normalize_lang(request.query_params.get("lang")) or url_lang(request)


def preferred_lang(request: Request, user: dict | None = None) -> str:
    """The visitor's standing preference: the account's saved language, then the picker's
    cookie, then Accept-Language, then the source language."""
    if user:
        code = normalize_lang(user.get("lang"))
        if code:
            return code
    return (
        normalize_lang(request.cookies.get(LANG_COOKIE))
        or parse_accept_language(request.headers.get("accept-language"))
        or SOURCE_LANG
    )


def request_lang(request: Request, user: dict | None = None) -> str:
    """The content language for this request, always a code from config.LANGUAGES.

    Explicit `lang` (`?lang=lt` or a `/lt/` URL prefix) > the account's saved language >
    the picker's cookie > Accept-Language > English. Unsupported values at any step are
    skipped, never an error, since clients pass whatever the phone or watch is set to.
    `user` is the viewer when the handler has one (a session login or a linked device's
    token); without it the account step is skipped. Handlers call this rather than reading
    `lang` themselves."""
    return explicit_lang(request) or preferred_lang(request, user)


def lang_path(code: str | None, path: str) -> str:
    """`path` (unprefixed, starting with /) under `code`'s URL prefix; English has none."""
    if not code or code == SOURCE_LANG:
        return path
    return f"/{code}{path}" if path != "/" else f"/{code}/"


def install_url_prefix(app) -> None:
    """Serve every page under `/<lang>/` too (`/lt/e/chess-day` is `/e/chess-day` in
    Lithuanian), by stripping a supported language code off the path before routing and
    remembering it in the scope (`url_lang`). `/en/...` works and means explicit English.

    Wraps the app's top-level ASGI handler rather than using `middleware=[...]`, because
    Litestar runs app-level middleware after routing."""
    app.asgi_handler = _url_prefix_middleware(app.asgi_handler)


def _strip_prefix(path: str) -> tuple[str, str | None]:
    segment, slash, rest = path[1:].partition("/")
    code = _BY_LOWER.get(segment.lower()) if segment else None
    if code is None:
        return path, None
    return "/" + rest, code


def _url_prefix_middleware(app):
    async def wrapped(scope, receive, send):
        outer = scope
        if scope["type"] == "http":
            path, code = _strip_prefix(scope["path"])
            if code:
                scope = dict(scope)
                scope["path"] = path
                raw = scope.get("raw_path")
                if raw:
                    scope["raw_path"] = b"/" + raw[1:].partition(b"/")[2]
                scope[URL_LANG] = code
        try:
            await app(scope, receive, send)
        finally:
            # The router writes the matched route on our copy; webstats, outside this
            # wrapper, reads it from the original.
            if scope is not outer and "path_template" in scope:
                outer["path_template"] = scope["path_template"]

    return wrapped


@pass_context
def lang_attrs(ctx, row: dict, field: str) -> Markup:
    """HTML attributes for one text field of an event or calendar row, for templates.

    Relative to the page's own language (`ui_lang`: English until the page's interface is
    translated, see `ui`): a field in another language says so with `lang`. A field we
    translated also gets `translate="no"`: it is already in the reader's language, and a
    browser's own translation of the page would garble it. Source text that isn't in the page
    language gets `lang` only (the browser may translate it). Nothing for text in the page's
    language."""
    page = ctx.get("ui_lang", SOURCE_LANG)
    shown = (row.get("translated") or {}).get(field)
    if shown:
        return Markup(f' lang="{shown}" translate="no"' if shown != page else "")
    source = row.get("source_lang") or SOURCE_LANG
    return Markup(f' lang="{source}"' if source != page else "")
