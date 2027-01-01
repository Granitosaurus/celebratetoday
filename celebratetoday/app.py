"""Litestar application factory."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode

from litestar import Litestar, Request
from litestar.config.csrf import CSRFConfig
from litestar.di import Provide
from litestar.exceptions import HTTPException, NotAuthorizedException
from litestar.middleware.session.client_side import CookieBackendConfig
from litestar.plugins.jinja import JinjaTemplateEngine
from litestar.response import Redirect, Response
from litestar.static_files import create_static_files_router
from litestar.template.config import TemplateConfig
from litestar.types import ASGIApp, Message, Receive, Scope, Send

from . import art, assets, db, emoji, i18n, services, ui, webstats
from .config import settings
from .mcp import plugin as mcp_plugin
from .routes import admin, agent, api, auth, cards, feeds, meta, pages, translations
from .web import current_user, render

log = logging.getLogger("celebratetoday")
HERE = Path(__file__).parent


def stats_events() -> dict[str, int]:
    """Aggregate activity counts for the operator dashboard (numbers only, no content)."""
    since = db.iso(db.now() - timedelta(hours=24))

    with db.read() as conn:

        def count(sql: str, *args: str) -> int:
            return conn.execute(sql.replace("COUNT(*)", "COUNT(*) AS n"), args).fetchone()["n"]

        return {
            "users_total": count("SELECT COUNT(*) FROM users"),
            "users_new_24h": count("SELECT COUNT(*) FROM users WHERE created_at >= ?", since),
            "logins_24h": count("SELECT COUNT(*) FROM users WHERE last_login_at >= ?", since),
            "events_total": count("SELECT COUNT(*) FROM events"),
            "events_new_24h": count("SELECT COUNT(*) FROM events WHERE created_at >= ?", since),
            "calendars_total": count("SELECT COUNT(*) FROM calendars"),
            "calendars_new_24h": count(
                "SELECT COUNT(*) FROM calendars WHERE created_at >= ?", since
            ),
            "claims_24h": count("SELECT COUNT(*) FROM claims WHERE created_at >= ?", since),
        }


stats = webstats.Stats("celebratetoday.app", settings.version, events=stats_events)


@asynccontextmanager
async def lifespan(app: Litestar) -> AsyncIterator[None]:
    db.init_db()
    tasks: list[asyncio.Task] = []
    if settings.stats_dir:
        tasks.append(asyncio.create_task(webstats.writer(stats, Path(settings.stats_dir))))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()


def http_exception_handler(request: Request, exc: HTTPException) -> Response:
    if request.url.path.startswith(("/api/v1/", "/mcp")):
        return agent.json_error(request, exc)  # bearer-token clients get JSON, not a login page
    if isinstance(exc, NotAuthorizedException):
        return Redirect(f"/auth/login?next={request.url.path}")
    try:
        user = current_user(request)
    except Exception:  # noqa: BLE001
        user = None
    return render(
        request,
        "error.html.jinja",
        status_code=exc.status_code,
        user=user,
        code=exc.status_code,
        detail=exc.detail,
    )


def unhandled_exception_handler(request: Request, exc: Exception) -> Response:
    # Litestar's default 500 leaves no traceback in the container logs here.
    log.error("unhandled %s on %s", type(exc).__name__, request.url.path, exc_info=exc)
    try:
        user = current_user(request)
    except Exception:  # noqa: BLE001
        user = None
    return render(
        request,
        "error.html.jinja",
        status_code=500,
        user=user,
        code=500,
        detail="Something went wrong on our side.",
    )


def _configure_jinja(engine: JinjaTemplateEngine) -> None:
    env = engine.engine

    def human(value: str | None) -> str:
        parsed = db.parse_iso(value)
        return parsed.strftime("%Y-%m-%d %H:%M UTC") if parsed else ""

    def events_url(base: dict, **changes) -> str:
        """/events URL with the current filters (`base`) plus changes; empty values drop out."""
        params = {k: v for k, v in {**base, **changes}.items() if v not in ("", None, 0, False)}
        if params.get("tab") == "public":
            del params["tab"]
        if params.get("view") == "all":
            del params["view"]
        return "/events" + (f"?{urlencode(params)}" if params else "")

    env.filters.update(human=human)
    env.globals.update(
        events_url=events_url,
        calendar_url=services.calendar_url,
        calendar_visibility=services.calendar_visibility,
        event_url=services.event_url,
        lang_attrs=i18n.lang_attrs,
        emoji_img=emoji.img,
        event_img=art.img,
        static_url=assets.url,
        **ui.GLOBALS,
        claim_kinds=services.CLAIM_KINDS,
    )


session_config = CookieBackendConfig(
    secret=settings.session_secret,
    secure=settings.base_url.startswith("https://"),
    max_age=60 * 60 * 24 * 30,
)

# All JS/CSS is served from /static (no inline scripts, styles or event
# handlers in the templates), which is what lets the CSP be this strict.
# img-src allows any https host because avatars come from users' servers;
# blob: is for the local previews of files picked for upload.
# form-action needs https: because browsers apply it to the redirect after
# the login POSTs, which go to the user's Mastodon or Bluesky server.
# frame-ancestors lets cloudhiker.net show the site in its frame. Don't add
# X-Frame-Options: it can't allow a single site, and Cloudhiker treats any
# value as a block. Our cookies are SameSite=Lax, so a framed page is logged out.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' https: data:",
        "connect-src 'self'",
        "font-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self' https:",
        "frame-ancestors 'self' https://cloudhiker.net",
    ]
)


def security_headers() -> dict[str, str]:
    headers = {
        "content-security-policy": CONTENT_SECURITY_POLICY,
        "x-content-type-options": "nosniff",
        "referrer-policy": "strict-origin-when-cross-origin",
        "permissions-policy": "camera=(), microphone=(), geolocation=(), payment=()",
    }
    if settings.base_url.startswith("https://"):
        headers["strict-transport-security"] = "max-age=31536000; includeSubDomains"
    return headers


def security_headers_middleware(app: ASGIApp) -> ASGIApp:
    """Add the security headers to *every* HTTP response.

    A plain ASGI wrapper rather than Litestar's ``response_headers`` because the
    latter is skipped for responses built by exception handlers (404/403/429
    pages), and those must be covered too.
    """
    extra = [(k.encode(), v.encode()) for k, v in security_headers().items()]

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {k.lower() for k, _ in headers}
                headers.extend((k, v) for k, v in extra if k not in present)
                message["headers"] = headers
            await send(message)

        await app(scope, receive, send_with_headers)

    return middleware


def shared_cache_middleware(app: ASGIApp) -> ASGIApp:
    """Set the cache policy of /static files, and drop Set-Cookie from every `public` response.

    The session and CSRF middlewares can add a cookie to any response. Cloudflare won't cache a
    response that sets one, and no cache should ever hand one person's cookie to the next. A
    picture needs no cookie: the next page view sets it.
    """

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return

        async def send_cacheable(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                path = scope["path"]
                if path.startswith("/static/") and message["status"] == 200:
                    version = parse_qs(scope["query_string"].decode("latin-1")).get("v", [None])[0]
                    policy = assets.cache_control(path.removeprefix("/static/"), version)
                    headers = [(k, v) for k, v in headers if k.lower() != b"cache-control"]
                    headers.append((b"cache-control", policy.encode()))
                cache = b",".join(v for k, v in headers if k.lower() == b"cache-control")
                if b"public" in cache.lower():
                    headers = [(k, v) for k, v in headers if k.lower() != b"set-cookie"]
                message["headers"] = headers
            await send(message)

        await app(scope, receive, send_cacheable)

    return middleware


def create_app() -> Litestar:
    return Litestar(
        route_handlers=[
            # Handlers live in Routers on purpose: registering a sync_to_thread handler directly
            # on the app when GET and POST share a path makes Litestar 2.24 wrap it twice.
            translations.router,
            pages.router,
            api.router,
            agent.router,
            admin.router,
            cards.router,
            feeds.router,
            auth.router,
            meta.oauth_client_metadata,
            meta.assetlinks,
            meta.robots,
            meta.sitemap,
            create_static_files_router(path="/static", directories=[HERE / "static"]),
        ],
        template_config=TemplateConfig(
            directory=HERE / "templates",
            engine=JinjaTemplateEngine,
            engine_callback=_configure_jinja,
        ),
        middleware=[
            security_headers_middleware,
            shared_cache_middleware,
            session_config.middleware,
        ],
        csrf_config=CSRFConfig(
            secret=settings.secret_key,
            cookie_secure=settings.base_url.startswith("https://"),
            # The Pebble settings page is bundled in the watchapp and has no session; what
            # these accept is protected by the link code and token instead. Share cards are
            # read-only, and Cloudflare won't cache a response that sets the CSRF cookie.
            # /api/v1 and /mcp take a bearer token (no cookies), and litestar-mcp checks the
            # Origin of what reaches /mcp.
            exclude=["^/api/pebble/", "^/card/", "^/api/v1/", "^/mcp"],
        ),
        dependencies={"user": Provide(current_user, sync_to_thread=True)},
        exception_handlers={
            HTTPException: http_exception_handler,
            Exception: unhandled_exception_handler,
        },
        lifespan=[lifespan],
        plugins=[mcp_plugin],
        debug=settings.debug,
        openapi_config=None,  # public site, no API docs
        request_max_body_size=1024 * 1024,
    )


app = create_app()
i18n.install_url_prefix(app)  # /lt/... pages; before webstats, which counts the URL as sent
webstats.install(app, stats)  # counts everything, including 404s and 429s
