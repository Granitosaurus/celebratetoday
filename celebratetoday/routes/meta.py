"""Machine-facing endpoints: robots.txt, the sitemap and the Bluesky OAuth client metadata."""

from __future__ import annotations

from xml.sax.saxutils import escape

from litestar import Response, get

from .. import bluesky, dates, db, services
from ..config import settings


@get("/oauth/client-metadata.json", sync_to_thread=False)
def oauth_client_metadata() -> dict:
    """Fetched by a user's authorization server: the URL of this is our client id."""
    return bluesky.client_metadata()


@get("/robots.txt", sync_to_thread=False)
def robots() -> Response:
    body = (
        "User-agent: *\nAllow: /\nDisallow: /auth/\nDisallow: /api/\nDisallow: /admin\n"
        "Disallow: /my/\nDisallow: /pebble/\nDisallow: /events?\nDisallow: /events/new\n\n"
        f"Sitemap: {settings.url('/sitemap.xml')}\n"
    )
    return Response(body, media_type="text/plain")


@get("/sitemap.xml", sync_to_thread=True)
def sitemap() -> Response:
    with db.read() as conn:
        cals = services.listed_calendars(conn, limit=5000)
        official = services.official_calendar(conn)
        events = conn.execute(
            """SELECT slug, updated_at FROM events e LEFT JOIN users u ON u.id = e.owner_id
               WHERE e.status = 'public' AND e.hidden = 0 AND COALESCE(u.banned, 0) = 0"""
        ).fetchall()
    urls = [
        f"<url><loc>{escape(settings.url(p))}</loc></url>"
        for p in ("/", "/events", "/calendars", "/about", "/terms")
    ]
    urls += [f"<url><loc>{escape(settings.url('/' + k))}</loc></url>" for k in dates.all_keys()]
    if official and official["event_count"]:
        cals = [official, *cals]
    for c in cals:
        urls.append(
            f"<url><loc>{escape(settings.url(services.calendar_url(c)))}</loc>"
            f"<lastmod>{c['updated_at'][:10]}</lastmod></url>"
        )
    for e in events:
        urls.append(
            f"<url><loc>{escape(settings.url('/e/' + e['slug']))}</loc>"
            f"<lastmod>{e['updated_at'][:10]}</lastmod></url>"
        )
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(urls)
        + "\n</urlset>\n"
    )
    return Response(body, media_type="application/xml")
