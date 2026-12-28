"""Download reference photos of species from iNaturalist, for `draw_events.py --photos`.

Reads a species list with {"name", "inat"} per line (seed/mushrooms.jsonl; lines with a false
`pick` are skipped) and saves up to three photos each as <slug>-1.jpg, -2, -3, with their
credits in credits.json. Only CC0 and CC BY photos: first the ones chosen for the species' page,
then the best liked research-grade observations. They are for the drawing step only and never
published, so they stay in data/, which is not in git.

Species that already have photos are skipped, so it can be stopped and run again.

    python3 scripts/reference_photos.py seed/mushrooms.jsonl data/mushrooms/refs
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from celebratetoday.slugs import slugify  # noqa: E402

API = "https://api.inaturalist.org/v1"
HEADERS = {"User-Agent": "celebratetoday (reference photos)"}
PAUSE = 1.1  # seconds between API calls: iNaturalist asks for at most 60 a minute
LICENSES = ("cc0", "cc-by")
PER_SPECIES = 3
BATCH = 30  # the most ids /taxa/<ids> takes


def get(url: str) -> bytes:
    for attempt in range(4):
        try:
            request = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(request, timeout=40) as answer:
                return answer.read()
        except OSError:
            if attempt == 3:
                raise
            time.sleep(5 * (attempt + 1))
    raise AssertionError


def api(path: str) -> list[dict]:
    time.sleep(PAUSE)
    return json.loads(get(f"{API}/{path}"))["results"]


def usable(photos: list[dict]) -> list[dict]:
    good = {p["id"]: p for p in photos if p.get("license_code") in LICENSES}
    return list(good.values())


def choose(taxon: dict) -> list[dict]:
    photos = usable([t["photo"] for t in taxon.get("taxon_photos") or []])
    if len(photos) < PER_SPECIES:
        query = {
            "taxon_id": taxon["id"],
            "photo_license": ",".join(LICENSES),
            "quality_grade": "research",
            "order_by": "votes",
            "per_page": 10,
        }
        found = api(f"observations?{urlencode(query)}")
        photos = usable(photos + [o["photos"][0] for o in found if o.get("photos")])
    return photos[:PER_SPECIES]


def download(slug: str, photos: list[dict], out: Path) -> tuple[str, list[dict]]:
    credits = []
    for i, p in enumerate(photos, 1):
        url = p.get("medium_url") or p["url"].replace("/square.", "/medium.")
        (out / f"{slug}-{i}.jpg").write_bytes(get(url))
        page = f"https://www.inaturalist.org/photos/{p['id']}"
        credits.append({"photo": page, "license": p["license_code"], "credit": p["attribution"]})
    return slug, credits


def main() -> int:
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    ledger = out / "credits.json"
    credits = json.loads(ledger.read_text()) if ledger.exists() else {}
    rows = [json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]
    slugs = {r["inat"]: slugify(r["name"]) for r in rows if r.get("pick", True)}
    todo = [i for i, slug in slugs.items() if not credits.get(slug)]
    print(f"{len(todo)} of {len(slugs)} species to fetch", flush=True)
    failed = []
    for start in range(0, len(todo), BATCH):
        ids = todo[start : start + BATCH]
        jobs = []
        with ThreadPoolExecutor(6) as pool:
            for taxon in api(f"taxa/{','.join(map(str, ids))}"):
                slug = slugs[taxon["id"]]
                jobs.append((slug, pool.submit(download, slug, choose(taxon), out)))
            for slug, job in jobs:
                try:
                    credits[slug] = job.result()[1]
                except OSError as err:
                    failed.append(f"{slug}: {err}")
        ledger.write_text(json.dumps(credits, indent=1, ensure_ascii=False) + "\n")
        print(f"{min(start + BATCH, len(todo))} done", flush=True)
    few = {s: len(credits.get(s, [])) for s in slugs.values()}
    print("fewer than three:", {s: n for s, n in few.items() if n < PER_SPECIES} or "none")
    print("failed:", failed or "none")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
