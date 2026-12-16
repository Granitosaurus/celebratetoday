"""Generate seed/calendars/moon-<year>.json: the year's new and full moons.

Phase times and the Moon's distance come from skyfield (JPL DE421). Full moons get their
traditional northern-hemisphere names; one within about 361,900 km of Earth is a supermoon.
Times are UTC (near midnight they land on the neighbouring local day).

    uvx --with skyfield --with numpy --from python python scripts/moon.py 2027
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from skyfield import almanac
from skyfield.api import load

year = int(sys.argv[1]) if len(sys.argv) > 1 else 2027
ts = load.timescale()
eph = load("de421.bsp")
earth, moon = eph["earth"], eph["moon"]
t0, t1 = ts.utc(year, 1, 1), ts.utc(year + 1, 1, 1)

NAMES = ["Wolf", "Snow", "Worm", "Pink", "Flower", "Strawberry", "Buck", "Sturgeon",
         "Harvest", "Hunter's", "Beaver", "Cold"]  # fmt: skip
ORIGIN = {
    "Wolf": "wolves howling in the deep of winter",
    "Snow": "the heaviest snow of the year",
    "Worm": "the ground thawing and earthworms returning",
    "Pink": "the early spring blooms of creeping phlox",
    "Flower": "flowers in full bloom",
    "Strawberry": "the short strawberry harvest",
    "Buck": "new antlers growing on bucks",
    "Sturgeon": "sturgeon being easy to catch in the lakes",
    "Harvest": "farmers harvesting by its light",
    "Hunter's": "hunters stocking up for winter",
    "Beaver": "beavers readying their winter lodges",
    "Cold": "the long, cold nights of December",
}  # fmt: skip

tt, ph = almanac.find_discrete(t0, t1, almanac.moon_phases(eph))
equinox = [
    t for t, k in zip(*almanac.find_discrete(t0, t1, almanac.seasons(eph))) if int(k) == 2
][0]
fulls = [t for t, k in zip(tt, ph) if int(k) == 2]
harvest = min(fulls, key=lambda t: abs(t.tt - equinox.tt))
events = []
for t, k in zip(tt, ph):
    k = int(k)
    if k not in (0, 2):
        continue
    d = t.utc_datetime()
    when = f"Peaks {d:%H:%M} UTC."
    if k == 0:
        events.append({
            "name": "New Moon", "emoji": "🌚", "month": d.month, "day": d.day, "year": year,
            "scope": "WW", "tags": "space nature",
            "description": f"The Moon sits between Earth and the Sun and its dark side faces us, "
            f"so the night sky is at its darkest, the best time for stargazing. {when}",
        })  # fmt: skip
        continue
    i = fulls.index(t)
    name = NAMES[d.month - 1]
    if t is harvest:
        name = "Harvest"
    elif fulls.index(harvest) + 1 == i:
        name = "Hunter's"
    km = (earth.at(t).observe(moon).distance().km)
    close = " A supermoon: near its closest to Earth, so it looks a little larger and brighter." if km < 361900 else ""  # fmt: skip
    far = " A micromoon: near its farthest from Earth, so it looks a little smaller." if km > 405000 else ""  # fmt: skip
    events.append({
        "name": f"Full {name} Moon" if name in ("Harvest", "Hunter's") else f"{name} Moon",
        "emoji": "🌝", "month": d.month, "day": d.day, "year": year, "scope": "WW",
        "tags": "space nature",
        "description": f"The full Moon, traditionally named for {ORIGIN[name]}.{close}{far} {when}",
    })  # fmt: skip

events.sort(key=lambda e: (e["month"], e["day"], e["name"]))
spec = {
    "title": f"Moon {year}",
    "blurb": "Every new and full moon of the year, with their traditional names and any supermoons. Dates are UTC.",
    "emoji": "🌝",
    "events": events,
}
out = Path(__file__).parent.parent / "seed" / "calendars" / f"moon-{year}.json"
out.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n")
print(f"wrote {len(events)} events to {out}")
