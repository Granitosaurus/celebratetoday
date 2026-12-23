"""Days that move: "third Monday of January", "47 days before Easter", a list of lunar dates.

A moving event is one event (one page, one set of likes) with a date per year in the
`event_dates` table. seed/moving.json says how each moves, by `rule` or by listed `dates`;
`ct moving import` works the dates out for `YEARS` and stores them.

Rules, with an optional +n/-n days at the end:
    3 mon jan       the third Monday of January
    last fri apr    the last Friday of April
    sun>=11-27      the first Sunday on or after November 27
    easter -47      from Western Easter;  pascha +56  from Orthodox Easter
    day 256         a day of the year
    end feb         the last day of February
    friday13        the year's first Friday the 13th
"""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

YEARS = range(2026, 2037)
DOW = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")

_OFFSET = re.compile(r"\s+([+-]\d+)$")
_NTH = re.compile(r"([1-5]|last) (\w{3}) (\w{3})")
_FROM = re.compile(r"(\w{3})>=(\d\d)-(\d\d)")


def easter(year: int) -> date:
    """Western Easter (the Gregorian computus)."""
    a, (b, c) = year % 19, divmod(year, 100)
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def pascha(year: int) -> date:
    """Orthodox Easter: the Julian computus, as a Gregorian date (good for 1900-2099)."""
    d = (19 * (year % 19) + 15) % 30
    e = (2 * (year % 4) + 4 * (year % 7) - d + 34) % 7
    month, day = divmod(d + e + 114, 31)
    return date(year, month, day + 1) + timedelta(days=13)


def resolve(rule: str, year: int) -> date:
    """The date a rule gives in a year; ValueError when the rule makes no sense."""
    base, shift = rule.strip(), 0
    if m := _OFFSET.search(base):
        base, shift = base[: m.start()], int(m[1])
    return _base(base, year) + timedelta(days=shift)


def _base(rule: str, year: int) -> date:
    if rule == "easter":
        return easter(year)
    if rule == "pascha":
        return pascha(year)
    if rule == "friday13":
        return next(d for m in range(1, 13) if (d := date(year, m, 13)).weekday() == 4)
    if m := re.fullmatch(r"day (\d{1,3})", rule):
        return date(year, 1, 1) + timedelta(days=int(m[1]) - 1)
    if (m := re.fullmatch(r"end (\w{3})", rule)) and m[1] in MONTHS:
        month = MONTHS.index(m[1]) + 1
        return date(year, month, calendar.monthrange(year, month)[1])
    if (m := _FROM.fullmatch(rule)) and m[1] in DOW:
        first = date(year, int(m[2]), int(m[3]))
        return first + timedelta(days=(DOW.index(m[1]) - first.weekday()) % 7)
    if (m := _NTH.fullmatch(rule)) and m[2] in DOW and m[3] in MONTHS:
        month, dow = MONTHS.index(m[3]) + 1, DOW.index(m[2])
        length = calendar.monthrange(year, month)[1]
        days = [d for d in range(1, length + 1) if date(year, month, d).weekday() == dow]
        n = -1 if m[1] == "last" else int(m[1]) - 1
        if n < len(days):
            return date(year, month, days[n])
    raise ValueError(f"unknown rule {rule!r}")


def dates_for(entry: dict, years: range = YEARS) -> list[date]:
    """An entry's date in each year: its rule's, with `dates` ({"2027": "03-20"}) winning. A
    year with neither is left out, so the event isn't shown on a day nobody knows."""
    fixed = entry.get("dates", {})
    out = []
    for year in years:
        if listed := fixed.get(str(year)):
            out.append(date.fromisoformat(f"{year}-{listed}"))
        elif rule := entry.get("rule"):
            out.append(resolve(rule, year))
    return out
