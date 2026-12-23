"""iCalendar and RSS feeds of a calendar."""

import re
import xml.etree.ElementTree as ET
from datetime import date

import pytest
from conftest import login_as, make_user

from celebratetoday import dates, db, feeds, services

SPEC = {
    "title": "Fun; days, all",
    "blurb": "Line",
    "events": [
        {"name": "Leap, Day", "emoji": "🎆", "month": 2, "day": 29, "description": "A; b\\c " * 12},
        {"name": "Blue <Monday>", "emoji": "🎆", "month": 1, "day": 19, "rule": "3 mon jan"},
        {"name": "Eclipse", "emoji": "🌑", "month": 1, "day": 17, "year": 2027},
        {"name": "Old Eclipse", "emoji": "🌑", "month": 1, "day": 17, "year": 2020},
        {"name": "Yesteryear", "emoji": "🎆", "month": 12, "day": 31},
        {"name": "Tomorrow", "emoji": "🎆", "month": 1, "day": 19},
    ],
}


@pytest.fixture
def cal(client, monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: date(2027, 1, 18))
    with db.connect() as conn:
        c, *_ = services.import_calendar_spec(conn, SPEC)
    return services.calendar_url(c)


def unfold(text):
    return text.replace("\r\n ", "").split("\r\n")


def test_ics(client, cal):
    r = client.get(f"{cal}/feed.ics")
    assert r.status_code == 200 and r.headers["content-type"] == "text/calendar; charset=utf-8"
    assert "public" in r.headers["cache-control"] and "set-cookie" not in r.headers
    assert all(len(line.encode()) <= 75 for line in r.content.decode().split("\r\n"))
    lines = unfold(r.text)
    assert "\n" not in "".join(lines) and lines[0] == "BEGIN:VCALENDAR"
    assert "X-WR-CALNAME:Fun\\; days\\, all" in lines
    leap = lines.index("SUMMARY:🎆 Leap\\, Day")
    assert lines[leap - 2 : leap] == [
        "DTSTART;VALUE=DATE:20240229",
        "RRULE:FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=29",
    ]
    assert lines[leap + 1].startswith("DESCRIPTION:A\\; b\\\\c")
    blue = [lines[i - 1] for i, x in enumerate(lines) if x == "SUMMARY:🎆 Blue <Monday>"]
    assert sorted(blue) == [
        f"DTSTART;VALUE=DATE:{d}" for d in ("20260119", "20270118", "20280117", "20290115")
    ]
    assert "SUMMARY:🌑 Eclipse" in lines and "SUMMARY:🌑 Old Eclipse" not in lines
    uids = [x for x in lines if x.startswith("UID:")]
    assert len(uids) == len(set(uids)) == lines.count("BEGIN:VEVENT") == lines.count("END:VEVENT")


def test_etag(client, cal):
    for kind in ("ics", "xml"):
        r = client.get(f"{cal}/feed.{kind}")
        again = client.get(f"{cal}/feed.{kind}", headers={"if-none-match": r.headers["etag"]})
        assert again.status_code == 304


def test_rss(client, cal):
    r = client.get(f"{cal}/feed.xml")
    assert r.headers["content-type"] == "application/rss+xml; charset=utf-8"
    channel = ET.fromstring(r.content).find("channel")
    assert channel.findtext("title") == "Fun; days, all · celebratetoday.app"
    items = [(i.findtext("title"), i.findtext("guid")[-10:]) for i in channel.iter("item")]
    assert items == [  # newest first, over the new year, nothing from the future
        ("January 18: Blue <Monday>", "2027-01-18"),
        ("January 17: Eclipse", "2027-01-17"),
    ]
    assert "Blue &lt;Monday&gt;</a>" in next(channel.iter("item")).findtext("description")


def test_rss_reaches_into_last_year(client, cal, monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: date(2027, 1, 5))
    r = client.get(f"{cal}/feed.xml")
    assert re.findall(r"#(\d{4}-\d\d-\d\d)</guid>", r.text) == ["2026-12-31"]
    assert "Thu, 31 Dec 2026 00:00:00 GMT" in r.text


def test_only_what_anyone_may_see(client):
    user = make_user()
    with db.connect() as conn:
        c = services.create_calendar(conn, user, "Mine", visibility="private")
    login_as(client, user)
    url = f"/user/{user['acct']}/calendar/mine"
    assert client.get(f"{url}/feed.ics").status_code == 404
    assert "feed.ics" not in client.get(url).text
    with db.connect() as conn:
        services.update_calendar(
            conn, user, c["id"], title="Mine", blurb="", emoji_="", visibility="unlisted"
        )
    assert client.get(f"{url}/feed.xml").status_code == 200
    assert client.get("/calendar/nope/feed.ics").status_code == 404


def test_pages_link_the_feeds(client, cal):
    page = client.get(cal).text
    assert f'href="{cal}/feed.xml"' in page and f"webcal://testserver{cal}/feed.ics" in page
    assert f'href="/lt{cal}/feed.xml"' in client.get(f"/lt{cal}").text
    assert client.get(f"/lt{cal}/feed.ics").status_code == 200
    assert "/calendar/international/feed.xml" in client.get("/").text


def test_fold_keeps_characters_whole():
    folded = feeds._fold("SUMMARY:" + "ąž🎆" * 40)
    assert folded.replace("\r\n ", "") == "SUMMARY:" + "ąž🎆" * 40
