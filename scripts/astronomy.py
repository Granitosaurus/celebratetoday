"""Fill in a year of seed/calendars/astronomy.json: eclipses, oppositions and elongations as
events of that year, and the dates Earth is nearest to and farthest from the Sun. Everything
else in the file (showers, birthdays) is written by hand and stays as it is. The solstices and
equinoxes are library events dated in seed/moving.json.

Times come from skyfield (JPL DE421 ephemeris), so the dates are computed, not scraped.
Solar eclipse circumstances are the published ones: add them to SOLAR for a new year.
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


def dist(t):
    return (earth.at(t) - sun.at(t)).distance().km


dist.step_days = 30
turning = {}
for finder, name in ((find_minima, "Perihelion"), (find_maxima, "Aphelion")):
    tt, _ = finder(t0, t1, dist)
    turning[f"Earth at {name}"] = f"{tt[0].utc_datetime():%m-%d}"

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

out = Path(__file__).parent.parent / "seed" / "calendars" / "astronomy.json"
spec = json.loads(out.read_text())
kept = [e for e in spec["events"] if e.get("year") != year]
for e in kept:
    if e["name"] in turning:
        e["dates"][str(year)] = turning[e["name"]]
events.sort(key=lambda e: (e["month"], e["day"], e["name"]))
spec["events"] = kept + events
out.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n")
print(f"wrote {len(events)} events of {year} to {out}")
