"""A calendar as an iCalendar feed (subscribe to it in a calendar app) and as RSS.

Both are made from `services.calendar_events` rows, already translated, and hold nothing about
the reader. Written by hand: the few properties we need don't justify a dependency.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time
from email.utils import format_datetime
from html import escape
from xml.sax.saxutils import escape as xml_escape

from . import dates, db, services
from .config import settings

# A fixed day repeats every year from here: a leap year, so February 29 has a start too, and
# always the same one, so an app never sees the event change.
FIRST_YEAR = 2024
RSS_DAYS = 14


def _host() -> str:
    return settings.base_url.split("://", 1)[-1].rstrip("/")


def _text(value: str) -> str:
    """RFC 5545 TEXT: escaped, on one line."""
    value = re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", "", value.replace("\r\n", "\n"))
    return re.sub(r"([\\;,])", r"\\\1", value).replace("\n", "\\n")


def _fold(line: str) -> str:
    """At most 75 bytes per line, never splitting a character; the rest continues after CRLF
    and a space."""
    out, size = [], 0
    for ch in line:
        n = len(ch.encode())
        if size + n > 75:
            out.append("\r\n ")
            size = 1
        out.append(ch)
        size += n
    return "".join(out)


def _title(e: dict) -> str:
    return f"{e['shown_emoji']} {e['name']}".strip()


def ics_years(today: date) -> tuple[int, ...]:
    """The years moving days are listed for."""
    return tuple(range(today.year - 1, today.year + 3))


def ics(c: dict, events: list[dict]) -> str:
    """`events` for `ics_years`. A fixed day is one yearly event; a moving one is an event per
    date; one of a single year stands alone."""
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//celebratetoday.app//calendar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_text(c['title'])}",
        f"X-WR-CALDESC:{_text(c['blurb'])}",
        "REFRESH-INTERVAL;VALUE=DURATION:P1D",
        "X-PUBLISHED-TTL:P1D",
    ]
    seen: set[str] = set()
    for e in events:
        uid = f"event-{e['id']}-{e['year']}" if e["moves"] else f"event-{e['id']}"
        if uid in seen:  # another date in the same year
            uid += f"-{e['month']:02}{e['day']:02}"
        seen.add(uid)
        url = settings.url(services.event_url(e))
        about = f"{e['description']}\n\n{url}" if e["description"] else url
        stamp = db.parse_iso(e["updated_at"])
        lines += [
            "BEGIN:VEVENT",
            f"UID:{uid}@{_host()}",
            f"DTSTAMP:{stamp:%Y%m%dT%H%M%SZ}",
            f"DTSTART;VALUE=DATE:{e['year'] or FIRST_YEAR:04}{e['month']:02}{e['day']:02}",
        ]
        if e["year"] is None:
            lines.append(f"RRULE:FREQ=YEARLY;BYMONTH={e['month']};BYMONTHDAY={e['day']}")
        lines += [
            f"SUMMARY:{_text(_title(e))}",
            f"DESCRIPTION:{_text(about)}",
            f"URL:{url}",
            "TRANSP:TRANSPARENT",  # doesn't make the day busy
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(map(_fold, lines)) + "\r\n"


def rss(c: dict, days: list[tuple[date, list[dict]]], self_url: str, lang: str) -> str:
    """One item per day that has events, newest first (`days` as given)."""
    page = settings.url(services.calendar_url(c))
    items = []
    for day, events in days:
        label = dates.label(day.month, day.day, lang)
        rows = "".join(
            f'<li><a href="{escape(settings.url(services.event_url(e)))}">{escape(_title(e))}</a>'
            + (f": {escape(e['description'])}" if e["description"] else "")
            + "</li>"
            for e in events
        )
        at = format_datetime(datetime.combine(day, time(), UTC), usegmt=True)
        title = f"{label}: {', '.join(e['name'] for e in events)}"
        if len(title) > 200:
            title = title[:199].rstrip(" ,") + "…"
        items.append(
            f"<item><title>{_xml(title)}</title>"
            f"<link>{_xml(settings.url('/' + dates.key(day.month, day.day)))}</link>"
            f'<guid isPermaLink="false">{_xml(page)}#{day.isoformat()}</guid>'
            f"<pubDate>{at}</pubDate>"
            f"<description>{_xml(f'<ul>{rows}</ul>')}</description></item>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
        f"<title>{_xml(c['title'])} · celebratetoday.app</title><link>{_xml(page)}</link>"
        f"<description>{_xml(c['blurb'] or c['title'])}</description><language>{lang}</language>"
        f'<atom:link href="{_xml(self_url)}" rel="self" type="application/rss+xml" />'
        f"<ttl>360</ttl>\n" + "\n".join(items) + "\n</channel></rss>\n"
    )


def _xml(value: str) -> str:
    return xml_escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value), {'"': "&quot;"})
