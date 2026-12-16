"""Generate seed/calendars/astronomy-<year>.json: the year's major astronomical events.

Times come from skyfield (JPL DE421 ephemeris), so the dates are computed, not scraped.
Eclipse circumstances and meteor-shower peak dates are the conventional published ones.
Dates and times are UTC: for people far from Greenwich an event near midnight falls on the
neighbouring local day, which the descriptions say.

    uv run --with skyfield --with numpy python scripts/astronomy.py 2027
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from skyfield import almanac, eclipselib
from skyfield.api import load
from skyfield.searchlib import find_maxima, find_minima

year = int(sys.argv[1]) if len(sys.argv) > 1 else 2027
ts = load.timescale()
eph = load("de421.bsp")
earth, sun = eph["earth"], eph["sun"]
t0, t1 = ts.utc(year, 1, 1), ts.utc(year + 1, 1, 1)
events: list[dict] = []


def add(t, name, emoji, description, tags="space science", show_time=True):
    d = t.utc_datetime()
    events.append(
        {
            "name": name, "emoji": emoji, "month": d.month, "day": d.day, "year": year,
            "scope": "WW", "tags": tags,
            "description": f"{description} (Peaks {d:%H:%M} UTC.)" if show_time else description,
        }
    )  # fmt: skip


def when(m, d):
    return ts.utc(year, m, d, 0)


def moon(t) -> str:
    pct = round(float(almanac.fraction_illuminated(eph, "moon", t)) * 100)
    if pct < 25:
        return f"The Moon is {pct}% lit, so skies are dark: a good year for it."
    if pct > 75:
        return f"The Moon is {pct}% lit, so moonlight will wash out the fainter meteors."
    return f"The Moon is {pct}% lit, a middling backdrop."


# Seasons and the Earth's distance from the Sun
t, y = almanac.find_discrete(t0, t1, almanac.seasons(eph))
names = {
    0: ("March Equinox", "🌱", "Day and night are nearly equal everywhere; spring begins in the north and autumn in the south."),
    1: ("June Solstice", "☀", "The longest day in the north and the shortest in the south."),
    2: ("September Equinox", "🍂", "Day and night are nearly equal everywhere; autumn begins in the north and spring in the south."),
    3: ("December Solstice", "❄", "The shortest day in the north and the longest in the south."),
}  # fmt: skip
for a, b in zip(t, y):
    n, e, d = names[int(b)]
    add(a, f"{n} {year}", e, d, "weather space")


def dist(t):
    return (earth.at(t) - sun.at(t)).distance().km


dist.step_days = 30
for finder, name, emoji, text in (
    (find_minima, "Perihelion", "🌎", "Earth is closest to the Sun"),
    (find_maxima, "Aphelion", "🌏", "Earth is farthest from the Sun"),
):
    tt, v = finder(t0, t1, dist)
    for a, km in zip(tt, v):
        add(a, f"Earth at {name} {year}", emoji, f"{text}, {km / 1e6:.1f} million km away. Seasons come from Earth's tilt, not this distance.")  # fmt: skip

# Moon: eclipses (lunar computed; solar from the NASA catalogue, they need a shadow path)
tt, yy, _ = eclipselib.lunar_eclipses(t0, t1, eph)
for a, k in zip(tt, yy):
    kind = eclipselib.LUNAR_ECLIPSES[int(k)]
    if kind == "Penumbral":
        add(a, f"Penumbral Lunar Eclipse {a.utc_datetime():%b} {year}", "🌕", "The full Moon dims only slightly in Earth's faint outer shadow; it is subtle and easy to miss.")  # fmt: skip
    else:
        add(a, f"{kind} Lunar Eclipse {year}", "🌕", f"A {kind.lower()} lunar eclipse: Earth's shadow crosses the full Moon.")  # fmt: skip

SOLAR = {
    2027: [
        (ts.utc(2027, 2, 6, 15, 58), "Annular Solar Eclipse", "💍", "The Moon is too far away to cover the Sun, leaving a bright ring of fire. The path crosses southern South America and the Atlantic; elsewhere in the south it is partial."),
        (ts.utc(2027, 8, 2, 10, 7), "Total Solar Eclipse", "🌑", "The Moon covers the Sun completely. The path crosses Spain, Morocco, Egypt and Saudi Arabia, with a totality of over six minutes, among the longest this century. Partial across Europe and Africa."),
    ]
}  # fmt: skip
for a, n, e, d in SOLAR.get(year, []):
    add(a, f"{n} {year}", e, d, "space science nature", show_time=False)

# Planets
for key, label, emoji in (
    ("mars", "Mars", "🔴"), ("jupiter barycenter", "Jupiter", "🪐"), ("saturn barycenter", "Saturn", "🪐"),
    ("uranus barycenter", "Uranus", "🔭"), ("neptune barycenter", "Neptune", "🔭"),
):  # fmt: skip
    tt, ev = almanac.find_discrete(t0, t1, almanac.oppositions_conjunctions(eph, eph[key]))
    for a, k in zip(tt, ev):
        if int(k) == 1:
            extra = " It needs binoculars or a telescope." if label in ("Uranus", "Neptune") else " It is up all night and at its brightest."  # fmt: skip
            add(a, f"{label} at Opposition {year}", emoji, f"{label} lines up opposite the Sun and is closest and best placed for viewing.{extra}")  # fmt: skip

for key, label, emoji in (("mercury", "Mercury", "🌟"), ("venus", "Venus", "✨")):
    p = eph[key]

    def elong(t, p=p):
        return earth.at(t).observe(p).separation_from(earth.at(t).observe(sun)).degrees

    elong.step_days = 5
    tt, v = find_maxima(t0, t1, elong)
    for a, deg in zip(tt, v):
        lp = earth.at(a).observe(p).apparent().ecliptic_latlon()[1].degrees
        ls = earth.at(a).observe(sun).apparent().ecliptic_latlon()[1].degrees
        east = (lp - ls) % 360 < 180
        sky = "after sunset in the evening sky" if east else "before sunrise in the morning sky"
        add(a, f"{label} Greatest {'Eastern' if east else 'Western'} Elongation {year}", emoji, f"{label} is {deg:.0f}° from the Sun, as far as it gets, and easiest to spot {sky}.")  # fmt: skip

# Meteor shower peaks (conventional dates), with the Moon's light that night
SHOWERS = {
    2027: [
        (1, 3, "Quadrantids", "Short, sharp peak of up to about 100 meteors an hour from the leftovers of an asteroid."),
        (4, 22, "Lyrids", "A modest 10 to 20 an hour, from the dust of comet Thatcher."),
        (5, 6, "Eta Aquariids", "Debris from Halley's Comet; best seen from the southern hemisphere and the tropics."),
        (8, 12, "Perseids", "The summer favourite: up to about 100 an hour on warm nights."),
        (10, 21, "Orionids", "Another gift of Halley's Comet, about 20 an hour."),
        (11, 17, "Leonids", "Fast meteors from comet Tempel-Tuttle, usually 10 to 15 an hour."),
        (12, 14, "Geminids", "The year's richest shower, often 100 or more an hour."),
    ]
}  # fmt: skip
for m, d, n, text in SHOWERS.get(year, []):
    tm = when(m, d)
    events.append(
        {
            "name": f"{n} Meteor Shower Peak {year}", "emoji": "🌠", "month": m, "day": d, "year": year,
            "scope": "WW", "tags": "space nature", "description": f"{text} {moon(tm)}",
        }
    )  # fmt: skip

events.sort(key=lambda e: (e["month"], e["day"], e["name"]))
spec = {
    "title": f"Astronomy {year}",
    "blurb": "The year's major sky events: eclipses, solstices, planet oppositions and meteor showers. Dates are UTC.",
    "emoji": "🔭",
    "events": events,
}
out = Path(__file__).parent.parent / "seed" / "calendars" / f"astronomy-{year}.json"
out.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n")
print(f"wrote {len(events)} events to {out}")
