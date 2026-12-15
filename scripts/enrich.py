"""LLM cleanup of the event library: tags from the fixed vocabulary, and a better key emoji.

Reads the database (CT_DATA_DIR), cuts it into batches of consecutive days (so the model
sees everything that shares a day and can make the emojis differ), asks `claude -p` for each
batch and writes one JSON file per batch. Nothing touches the database here. Review and
apply with:

    uv run ct enrich <out>/batch-007.json            # dry run: prints every change
    uv run ct enrich <out>/batch-007.json --apply

Usage:
    uv run python scripts/enrich.py --out build/enrich            # all batches, 4 at a time
    uv run python scripts/enrich.py --out build/enrich --only 7   # one batch
    uv run python scripts/enrich.py --out build/enrich --retry    # redo batches with bad rows

Only event names, dates and countries leave the machine (all public data).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from celebratetoday import db, emoji, services  # noqa: E402

PROMPT = """You are cleaning up a catalogue of "special days" (observances) for a small web \
site and a Pebble smartwatch app. For EACH event below, return:

  tags   1 to 3 tags from this fixed vocabulary (use the key, nothing else):
{vocab}
  emoji  ONE key emoji that visually stands for the event.

Rules for emoji:
- A single emoji character that exists in Unicode 15 or earlier and renders as one codepoint
  (no flags, no skin tones, no ZWJ sequences, no keycaps). Prefer simple, widely used ones.
- It must make sense for THAT event (a food day gets that food; "International Cat Day" gets a
  cat). The current emoji is often wrong or a generic guess: replace it when it is.
- Events on the same day (the `date` field) must get DIFFERENT emoji, so a watch can tell them
  apart. Across days repeats are fine but avoid lazy defaults (🎉, 📅, 🌍) unless nothing fits.
- If the current emoji is already good and unique on its day, keep it.

Tag rules: pick what the event is ABOUT, not where it is observed. Religious observances get
`faith`; military/veteran/war commemorations `military`; partisan or party-political days
`politics`; add a second topic tag too when it applies (e.g. "National Taco Day": food).
Use `humor` for silly invented days.

Answer with ONLY a JSON array, one object per event, same order, no commentary:
[{{"id": 12, "tags": ["food", "sweets"], "emoji": "🍫"}}, ...]

Events (id | date MM-DD | scope | name | current emoji):
{rows}
"""


def load_events() -> list[dict]:
    with db.read() as conn:
        return conn.execute(
            "SELECT id, name, month, day, scope, emoji, tags FROM events WHERE status = 'public'"
            " ORDER BY month, day, id"
        ).fetchall()


def make_batches(events: list[dict], size: int) -> list[list[dict]]:
    """Whole days only, so one day is never split across two batches."""
    batches: list[list[dict]] = []
    cur: list[dict] = []
    last = None
    for e in events:
        key = (e["month"], e["day"])
        if cur and key != last and len(cur) >= size:
            batches.append(cur)
            cur = []
        cur.append(e)
        last = key
    if cur:
        batches.append(cur)
    return batches


def ask(batch: list[dict], model: str) -> list[dict]:
    vocab = "\n".join(f"    {k}: {v}" for k, v in services.TAGS.items())
    rows = "\n".join(
        f"{e['id']} | {e['month']:02d}-{e['day']:02d} | {e['scope']} | {e['name']} "
        f"| {e['emoji'] or '-'}"
        for e in batch
    )
    out = subprocess.run(
        ["claude", "-p", "--model", model, "--no-session-persistence", "--tools", ""],
        input=PROMPT.format(vocab=vocab, rows=rows),
        capture_output=True,
        text=True,
        timeout=900,
        check=True,
    ).stdout
    start, end = out.find("["), out.rfind("]")
    return json.loads(out[start : end + 1])


def check(batch: list[dict], answer: list[dict]) -> tuple[list[dict], list[str]]:
    """Keep rows that are valid; report the rest (unknown id, bad emoji, a repeat on the day)."""
    by_id = {e["id"]: e for e in batch}
    good, problems, seen = [], [], {}
    for r in answer:
        e = by_id.get(r.get("id"))
        if not e:
            problems.append(f"unknown id {r.get('id')}")
            continue
        mark = emoji.normalize(r.get("emoji", ""))
        tags = services.clean_tags(r.get("tags", []))
        if not mark:
            problems.append(f"#{e['id']} {e['name']!r}: bad emoji {r.get('emoji')!r}")
        elif (day := (e["month"], e["day"], mark)) in seen:
            problems.append(f"#{e['id']} {e['name']!r}: {mark} repeats on the day")
        else:
            seen[day] = e["id"]
        if not tags:
            problems.append(f"#{e['id']} {e['name']!r}: no valid tags")
        good.append({"id": e["id"], "name": e["name"], "tags": tags.split(), "emoji": mark or ""})
    missing = set(by_id) - {r.get("id") for r in answer}
    if missing:
        problems.append(f"{len(missing)} events missing from the answer")
    return good, problems


def run_one(i: int, batch: list[dict], out: Path, model: str) -> tuple[int, int, list[str]]:
    for attempt in (1, 2):
        try:
            rows, problems = check(batch, ask(batch, model))
            break
        except Exception as exc:  # noqa: BLE001 - bad JSON, timeout: try once more
            rows, problems = [], [f"attempt {attempt}: {exc}"]
    (out / f"batch-{i:03d}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n")
    if problems:
        (out / f"batch-{i:03d}.problems.txt").write_text("\n".join(problems) + "\n")
    return i, len(rows), problems


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--size", type=int, default=120, help="events per batch (whole days)")
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--only", type=int, action="append", help="batch number(s) to run")
    ap.add_argument("--retry", action="store_true", help="only batches that left a problems file")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    batches = make_batches(load_events(), args.size)
    todo = [
        i
        for i in range(len(batches))
        if (args.only is None or i in args.only)
        and (not args.retry or (args.out / f"batch-{i:03d}.problems.txt").exists())
        and (args.retry or args.only or not (args.out / f"batch-{i:03d}.json").exists())
    ]
    print(f"{len(batches)} batches, running {len(todo)}")
    with ThreadPoolExecutor(args.workers) as pool:
        for i, n, problems in pool.map(
            lambda i: run_one(i, batches[i], args.out, args.model), todo
        ):
            print(f"batch {i:03d}: {n} rows, {len(problems)} problems")


if __name__ == "__main__":
    main()
