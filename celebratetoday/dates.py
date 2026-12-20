"""Calendar helpers for a year without a year: `mm-dd` keys, day-of-year, labels.

The site's unit is "a day of the year". Entries carry a month and a day and,
only for floating days (US Labor Day is a different date every year), an
explicit year. Day-of-year numbers are leap-aware and always resolved against
a concrete year, because `/60` is Feb 29 in 2028 and Mar 1 in 2027.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime

MONTH_NAMES = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
# February has 29 so that Feb 29 is a real page.
DAYS_IN_MONTH = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
KEY_RE = re.compile(r"^(\d{2})-(\d{2})$")


def is_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def is_valid(month: int, day: int) -> bool:
    return 1 <= month <= 12 and 1 <= day <= DAYS_IN_MONTH[month - 1]


def key(month: int, day: int) -> str:
    return f"{month:02d}-{day:02d}"


def parse_key(value: str) -> tuple[int, int] | None:
    """'07-20' -> (7, 20), or None when malformed or not a real day."""
    match = KEY_RE.match(value or "")
    if not match:
        return None
    month, day = int(match.group(1)), int(match.group(2))
    return (month, day) if is_valid(month, day) else None


def _locale(lang: str):
    from babel import Locale

    return Locale.parse(lang, sep="-")


def label(month: int, day: int, lang: str = "en") -> str:
    """'December 26'; in another language the way it writes a day and month (Lithuanian
    'gruodžio 26 d.': the month is in the genitive, which only a date format knows)."""
    if lang == "en":
        return f"{MONTH_NAMES[month - 1]} {day}"
    from babel.dates import format_skeleton

    return format_skeleton("MMMMd", date(2000, month, day), locale=_locale(lang))


def month_name(month: int, lang: str = "en") -> str:
    """The month on its own (a heading), nominative: 'gruodis'."""
    if lang == "en":
        return MONTH_NAMES[month - 1]
    return _locale(lang).months["stand-alone"]["wide"][month]


def month_abbr(month: int, lang: str = "en") -> str:
    if lang == "en":
        return MONTH_NAMES[month - 1][:3]
    return _locale(lang).months["stand-alone"]["abbreviated"][month]


def weekday_heads(lang: str = "en") -> list[str]:
    """Monday-first two-letter headings for the month grid ('Mo'...; Lithuanian 'Pr'...)."""
    if lang == "en":
        return ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
    short = _locale(lang).days["format"]["short"]
    return [short[i] for i in range(7)]


def day_of_year(month: int, day: int, year: int) -> int:
    lengths = list(DAYS_IN_MONTH)
    if not is_leap(year):
        lengths[1] = 28
    return sum(lengths[: month - 1]) + day


def from_day_of_year(n: int, year: int) -> tuple[int, int] | None:
    """1..365/366 -> (month, day) in `year`; None when out of range."""
    lengths = list(DAYS_IN_MONTH)
    if not is_leap(year):
        lengths[1] = 28
    if n < 1 or n > sum(lengths):
        return None
    month = 1
    for length in lengths:
        if n <= length:
            return month, n
        n -= length
        month += 1
    return None  # unreachable


def prev_next(month: int, day: int) -> tuple[tuple[int, int], tuple[int, int]]:
    """Neighbouring days in the 366-day site calendar, wrapping at the year ends."""
    if day > 1:
        prev = (month, day - 1)
    else:
        pm = 12 if month == 1 else month - 1
        prev = (pm, DAYS_IN_MONTH[pm - 1])
    if day < DAYS_IN_MONTH[month - 1]:
        nxt = (month, day + 1)
    else:
        nxt = (1 if month == 12 else month + 1, 1)
    return prev, nxt


def today() -> date:
    """Today in UTC. The browser nudges to the local date via app.js when it differs."""
    return datetime.now(UTC).date()


def all_keys() -> list[str]:
    return [key(m, d) for m in range(1, 13) for d in range(1, DAYS_IN_MONTH[m - 1] + 1)]


# The moon, for the front page's sky box. Mean synodic month from a known new moon; good to
# within a day, which is all a "waxing gibbous" label needs.
SYNODIC = 29.530588853
_NEW_MOON = datetime(2000, 1, 6, 18, 14, tzinfo=UTC)
MOON_PHASES = [
    ("New moon", "🌑"),
    ("Waxing crescent", "🌒"),
    ("First quarter", "🌓"),
    ("Waxing gibbous", "🌔"),
    ("Full moon", "🌕"),
    ("Waning gibbous", "🌖"),
    ("Last quarter", "🌗"),
    ("Waning crescent", "🌘"),
]


def moon(day: date) -> dict:
    """{'name', 'emoji', 'lit' (percent), 'age' (whole days since new)} at noon UTC on `day`."""
    import math

    noon = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
    age = ((noon - _NEW_MOON).total_seconds() / 86400) % SYNODIC
    name, emoji = MOON_PHASES[round(age / SYNODIC * 8) % 8]
    lit = round((1 - math.cos(2 * math.pi * age / SYNODIC)) / 2 * 100)
    return {"name": name, "emoji": emoji, "lit": lit, "age": int(age)}
