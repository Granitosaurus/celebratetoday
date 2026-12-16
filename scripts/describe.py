"""LLM descriptions for the event library: one short plain sentence per event, shown on the
event page and on the watch (hold Select).

Same shape as enrich.py: reads the database (CT_DATA_DIR), asks `claude -p` for batches of
events that have no description, and writes one JSON file per batch. Nothing touches the
database here. Review and apply with:

    uv run ct describe <out>/batch-007.json            # dry run: prints every change
    uv run ct describe <out>/batch-007.json --apply

Usage:
    uv run python scripts/describe.py --out build/describe             # all batches
    uv run python scripts/describe.py --out build/describe --only 7    # one batch
    uv run python scripts/describe.py --out build/describe --retry     # batches with bad rows

Only event names, dates, countries and tags leave the machine (all public data).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from celebratetoday import db  # noqa: E402

MAX_CHARS = 170  # fits a handful of lines on a watch screen

PROMPT = """You are writing the one-line descriptions of "special days" (observances) for a \
small web site and a Pebble smartwatch app. For EACH event below write ONE description.

Rules:
- One plain sentence, 50 to {limit} characters, present tense, no markdown, no emoji, no quotes.
- Say what the day is about and, when it is natural, how people mark it. Friendly, concrete.
- Do not start with the event name or "This day"; do not repeat the name word for word.
- Only state facts you are confident about. Never invent founders, years, statistics or
  organisations. For light-hearted food, pet or "National ..." days say what it celebrates and
  a simple way to join in. For an event you do not recognise, describe what the name implies,
  without made-up detail.
- Religious, military and political observances: neutral and factual, no judgement.
- The `scope` is the country (WW = worldwide); mention it only when it matters.

Answer with ONLY a JSON array, one object per event, same order, no commentary:
[{{"id": 12, "description": "Celebrates ..."}}, ...]

Events (id | date MM-DD | scope | tags | name):
{rows}
"""


def load_events() -> list[dict]:
    with db.read() as conn:
        return conn.execute(
            "SELECT id, name, month, day, scope, tags FROM events"
            " WHERE status = 'public' AND description = '' ORDER BY month, day, id"
        ).fetchall()


def ask(batch: list[dict], model: str) -> list[dict]:
    rows = "\n".join(
        f"{e['id']} | {e['month']:02d}-{e['day']:02d} | {e['scope']} | {e['tags'] or '-'} "
        f"| {e['name']}"
        for e in batch
    )
    out = subprocess.run(
        ["claude", "-p", "--model", model, "--no-session-persistence", "--tools", ""],
        input=PROMPT.format(limit=MAX_CHARS, rows=rows),
        capture_output=True,
        text=True,
        timeout=900,
        check=True,
    ).stdout
    start, end = out.find("["), out.rfind("]")
    return json.loads(out[start : end + 1])


def check(batch: list[dict], answer: list[dict]) -> tuple[list[dict], list[str]]:
    by_id = {e["id"]: e for e in batch}
    good, problems = [], []
    for r in answer:
        e = by_id.get(r.get("id"))
        if not e:
            problems.append(f"unknown id {r.get('id')}")
            continue
        text = " ".join(str(r.get("description", "")).split())
        if not 30 <= len(text) <= MAX_CHARS + 20:
            problems.append(f"#{e['id']} {e['name']!r}: description of {len(text)} characters")
            continue
        if e["name"].lower() in text.lower()[: len(e["name"]) + 2]:
            problems.append(f"#{e['id']} {e['name']!r}: starts with the name")
        good.append({"id": e["id"], "name": e["name"], "description": text})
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
    problems_file = out / f"batch-{i:03d}.problems.txt"
    if problems:
        problems_file.write_text("\n".join(problems) + "\n")
    elif problems_file.exists():
        problems_file.unlink()
    return i, len(rows), problems


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--size", type=int, default=100, help="events per batch")
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--only", type=int, action="append", help="batch number(s) to run")
    ap.add_argument("--retry", action="store_true", help="only batches that left a problems file")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    events = load_events()
    batches = [events[i : i + args.size] for i in range(0, len(events), args.size)]
    todo = [
        i
        for i in range(len(batches))
        if (args.only is None or i in args.only)
        and (not args.retry or (args.out / f"batch-{i:03d}.problems.txt").exists())
        and (args.retry or args.only or not (args.out / f"batch-{i:03d}.json").exists())
    ]
    print(f"{len(events)} events, {len(batches)} batches, running {len(todo)}")
    with ThreadPoolExecutor(args.workers) as pool:
        for i, n, problems in pool.map(
            lambda i: run_one(i, batches[i], args.out, args.model), todo
        ):
            print(f"batch {i:03d}: {n} rows, {len(problems)} problems")


if __name__ == "__main__":
    main()
