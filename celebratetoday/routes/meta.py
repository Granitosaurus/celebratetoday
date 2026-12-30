"""Machine-facing endpoints: robots.txt, the sitemap, the Bluesky OAuth client metadata and the
Android app's Digital Asset Links."""

from __future__ import annotations

from xml.sax.saxutils import escape

from litestar import Response, get

from .. import bluesky, dates, db, services
from ..config import settings

SHARED_HOUR = {"cache-control": "public, max-age=3600"}  # the same for everybody


@get("/oauth/client-metadata.json", sync_to_thread=False)
def oauth_client_metadata() -> dict:
    """Fetched by a user's authorization server: the URL of this is our client id."""
    return bluesky.client_metadata()


# SHA-256 fingerprints of the certificate(s) the Android app (github.com/Granitosaurus/
# celebratetoday-android) is signed with: GitHub releases and F-Droid share one key. With
# this listed, the app opens the site full screen, with no browser URL bar.
ANDROID_APP_ID = "app.celebratetoday"
ANDROID_CERT_SHA256 = (
    "63:E5:A6:CC:70:20:6F:D1:3B:F3:AE:CD:DB:BD:6C:50:8D:65:BA:8D:C8:90:08:04:52:3C:46:AD:38:2D:DD:F2",
)


@get("/.well-known/assetlinks.json", sync_to_thread=False)
def assetlinks() -> list[dict]:
    """Digital Asset Links: this site vouches for the Android app, so it can show it full
    screen as a Trusted Web Activity."""
    return [
        {
            "relation": ["delegate_permission/common.handle_all_urls"],
            "target": {
                "namespace": "android_app",
                "package_name": ANDROID_APP_ID,
                "sha256_cert_fingerprints": list(ANDROID_CERT_SHA256),
            },
        }
    ]


@get("/robots.txt", sync_to_thread=False)
def robots() -> Response:
    body = (
        "User-agent: *\nAllow: /\nDisallow: /auth/\nDisallow: /api/\nDisallow: /admin\n"
        "Disallow: /my/\nDisallow: /pebble/\nDisallow: /events?\nDisallow: /events/new\n"
        # a carousel's position: the same page again, for every event, year and language
        "Disallow: /*?story=\nDisallow: /*&story=\n\n"
        f"Sitemap: {settings.url('/sitemap.xml')}\n"
    )
    return Response(body, media_type="text/plain", headers=SHARED_HOUR)


@get("/sitemap.xml", sync_to_thread=True)
def sitemap() -> Response:
    with db.read() as conn:
        cals = services.listed_calendars(conn, limit=5000)
        intl = services.international_calendar(conn)
        events = conn.execute(
            """SELECT slug, updated_at FROM events e LEFT JOIN users u ON u.id = e.owner_id
               WHERE e.status = 'public' AND e.hidden = 0 AND COALESCE(u.banned, 0) = 0"""
        ).fetchall()
    urls = [
        f"<url><loc>{escape(settings.url(p))}</loc></url>"
        for p in ("/", "/events", "/calendars", "/about", "/terms")
    ]
    urls += [f"<url><loc>{escape(settings.url('/' + k))}</loc></url>" for k in dates.all_keys()]
    if intl and intl["event_count"]:
        cals = [intl, *cals]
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
    return Response(body, media_type="application/xml", headers=SHARED_HOUR)
