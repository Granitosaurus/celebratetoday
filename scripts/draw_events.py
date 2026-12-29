"""Draw event pictures as SVG with Claude Code, for events whose key emoji is a poor likeness.

The steps, each a `claude -p` call (the method comes from newmoji.quest):
  1. spec     Opus decides what to draw, or that the emoji is already right and nothing is needed
  2. drawing  Sonnet writes the SVG, looks at it as the site would print it, and corrects it
A file that can't be used is drawn once more, by Opus. Drawings are then reviewed by a person
(review_art.py); one marked for redo is drawn again by Opus, following the note.

With --verify Claude also judges each drawing: one call says what it sees without being told, a
second compares that to the spec, and a drawing that fails is redrawn once and judged again. Off by
default: it was 63% of the cost of the first 300 animals, and most of what it rejected was used.

Nothing touches the database or the site. Results go to data/event-art/<calendar>/: `<slug>.svg`,
`.press.webp` and `.flat.webp` exist only for approved drawings, `<slug>.1.svg` and `.2.svg` are
the attempts, `<slug>.json` the record. Runs of up to 100 events also get contact sheets,
data/event-art/overview-NN.png.
Finished steps are skipped, so a run can be stopped and started again.

    uv run --group press python scripts/draw_events.py --backfill              # the next 20
    uv run --group press python scripts/draw_events.py --backfill --limit 50 --calendar animals
    uv run --group press python scripts/draw_events.py --backfill --dry-run    # what is left
    uv run --group press python scripts/draw_events.py --pilot
    uv run --group press python scripts/draw_events.py --pilot canary          # name contains
    uv run --group press python scripts/draw_events.py --pilot --redo canary   # start it over
    uv run --group press python scripts/draw_events.py --calendar animals --emoji 🐦 --limit 20
    uv run --group press python scripts/draw_events.py --flagged   # marked in review_art.py

With --photos DIR the spec and the drawing also get reference photos (DIR/<slug>-1.jpg, -2 ...), for
species a model knows too little about. Events without photos there are drawn as usual.

--backfill is the everyday one: run it whenever there are credits to spare. It covers the calendars
in DRAWN (add a new one there), or just the one given with --calendar. It takes events that
have no drawing yet, half-done ones first, then the days coming up soonest, so what it makes is
soon seen. A drawing costs roughly $0.30 at API prices.

Look through the results with scripts/review_art.py, put them on the site with publish_art.py.

Needs `claude` (uses its login, never an API key) and `rsvg-convert` (in the dev shell). Run it
in a normal terminal. Only seed event names, descriptions and emoji are sent.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import press_emoji  # noqa: E402
from press_art import art  # noqa: E402

from celebratetoday import emoji  # noqa: E402
from celebratetoday.slugs import slugify  # noqa: E402

OUT = ROOT / "data" / "event-art"
PUBLISHED = ROOT / "seed" / "art"
# What --backfill draws. A list, not the folders in seed/art: a new calendar has none yet.
DRAWN = (
    *("animals", "dishes", "events", "flowers"),
    *("fruit-and-vegetables", "holidays-au", "minerals", "mushrooms"),
)
CHOICES = "choices.json"  # in OUT: what review_art.py was told, {"animals/capybara": {"redo": why}}
MODELS = {"opus": "claude-opus-5-6", "sonnet": "claude-sonnet-5-6"}
SPEC_CAP, DRAW_CAP, CHECK_CAP = "0.30", "1.50", "0.40"  # safety stop per call, in API-price dollars
SPEC_PHOTOS_CAP = "0.60"  # looking at photos takes a few more turns
STALLED = 420  # seconds: a call normally takes under 200, so one this slow is hung
PER_PAGE = 25  # events on one overview picture
OVERVIEW_MAX = 100  # a larger run gets no overview: it takes minutes, and review_art.py shows all
GIVE_UP = 5  # events in a row that end in an error: a usage limit or an outage, so stop
PAPER = (240, 237, 230)  # --color-paper in assets/app.css

# The first eight are the ones the image models drew (docs/design/emoji-art), for comparison.
PILOT = {
    "animals": [
        "Atlantic canary",
        "Andean cock-of-the-rock",
        "Sarus crane",
        "American paddlefish",
        "Capybara",
        "Jackson's chameleon",
        "Regent honeyeater",  # a species models know less well
    ],
    "fruit-and-vegetables": [
        "Rambutan",
        "Kohlrabi",
        "Chestnut",  # control: 🌰 is right, so the spec should say so
    ],
    "events": [
        "National Lamington Day",  # one specific cake out of 22 that share 🍰
        "Harmony Day",  # abstract
        "Dante Day",  # a real person
    ],
}

SPEC_PROMPT = """You are preparing a drawing spec for the picture of one entry in a calendar of \
special days.

Entry: {name}
Calendar: {calendar}
Description: {description}
Current emoji: {emoji}

First decide whether the current emoji already is a good picture of this entry. It is when it \
shows this very thing (🌰 for Chestnut). It is not when it only shows the wider group (🐦 for a \
canary, 🍰 for one particular cake) or a vague symbol. If it is good, set emoji_fits to true and \
keep the other fields short.

Then choose the subject:
- A species, food or object: draw exactly that, in its typical, most recognisable form.
- An observance or idea: one concrete object, or a tight group of two or three, that belongs to \
this day in particular.
- A person or a religious figure: an object they are known for, never their face or body.
- A day of mourning: something quiet and respectful.
- No writing, letters, numbers, logos or flags.

Use what you reliably know and the description. Return JSON:
- emoji_fits, and fits_why in one sentence
- subject: what to draw, in one sentence
- view: the most recognisable simple pose or angle
- proportions: 3 to 5 comparisons that give the outline its character, each measurable in the \
picture ("neck as long as the body and a quarter as thick", not "long neck")
- palette: 3 to 7 named parts with a hex colour each
- must_have: 3 to 5 identifying marks, each countable or checkable ("3 horns: one on the nose, \
two above the eyes", not "horned")
- not_to_confuse: 1 or 2 lookalikes and what separates them
- parts: 3 to 14 ids for the SVG groups, back to front, lowercase with hyphens
- unsure: anything you do not reliably know
"""

DRAW_PROMPT = """Create a standalone SVG picture in the style of an emoji (viewBox 0 0 512 512, \
no external assets, text, scripts, style sheets, filters or raster images) for "{name}", \
following this spec:

{spec}
{feedback}
Get the outline right first, from view and proportions, and only then add the marks.

Style:
- Soft: gentle gradients from <defs>, light from the top left, no outlines
- Natural proportions; for animals a slightly larger head and eye
- Slightly exaggerate every must_have; leave out detail that does not help identify the subject
- Smooth curves, few shapes, clear layering
- Bills and mouths are closed unless the spec needs them open; the two halves of an open bill meet \
at a hinge on the face
- Fill the square with a margin of about 20. Transparent: no background, ground or shadow
- One <g id="..."> per entry in parts, in that order

It will be printed as a coarse newspaper halftone, about 46 dots across, on cream paper. So:
- The press darkens a lot. Make large mid-tone areas lighter and more saturated than in nature: a \
brown animal needs a warm light brown
- But what is black or very dark in nature stays dark, never pastel: a raven is charcoal (about \
#25272d to #454a50), with a few clearly lighter sheen patches and feather edges to show its form
- Pure white prints as bare paper. Give white parts light grey or tinted shading, and a darker \
edge or neighbour
- No must_have may depend on a line thinner than about 12 units
- Neighbouring parts need clearly different lightness, not only a different hue

Save it as ./emoji.svg and run `./render` (the only command you can run). It writes ./check.png: \
the drawing, the printed version, and the drawing at 72 px and 24 px enlarged. Open that with \
the Read tool. Fix what fails, at most twice.

Done when:
- every must_have is visible in the drawing and its count is right
- the subject is still recognisable in the printed version and the silhouette is clear at 24 px
- every entry in proportions holds when you compare the parts in the picture
- every part is connected to its neighbour, and nothing is clipped
- nothing reads as something else by accident, such as marks that form a face or a crest that \
looks like a hat
- it could not be mistaken for anything in not_to_confuse
"""

BLIND_PROMPT = """Open ./picture.png and ./small.png with the Read tool. They show the same \
small illustration, large and at icon size. You are not told what it is meant to be. Return JSON:
- sees: what is in the picture, in one or two plain sentences
- guess: what it most likely depicts, as specifically as you can honestly tell
- also_looks_like: other things it, or a part of it, could be taken for at a glance; empty if none
- odd: anything misshapen, disconnected, badly proportioned or confusing; empty if nothing
"""

CHECK_PROMPT = """You decide whether an illustration is good enough to publish for "{name}" in a \
calendar of special days. Someone else drew it. Open ./picture.png and ./print.png (as the site \
prints it, a coarse halftone) with the Read tool.

What it should show:
{spec}

What someone said who saw it without knowing the subject:
{blind}

Compare the picture itself with the spec. They could not be expected to name an exact species or \
the special day, but what they saw should be the right kind of thing.

Fail it when:
- the overall shape or proportions are wrong for the subject, even if every mark is present
- it, or a prominent part, reads as something else (a crest as a hat, scars as a sleeping face)
- a mark that identifies the subject is missing or wrong
- parts are disconnected, tangled or clipped
- the subject cannot be recognised in the printed version
Do not fail it for its simple emoji style, for exact shades, or for one minor mark being off.

Return JSON:
- passed
- reason: one sentence
- fixes: for a failed picture, 1 to 5 concrete changes for whoever draws it again; else empty
"""

PHOTOS_SPEC = """
Reference photos of the subject: {files}. Open them all with the Read tool first. Take shape, \
proportions, colours and marks from what they have in common, and trust them over your memory. \
They can show young, old or damaged specimens: describe a typical one in its prime. Ignore the \
surroundings, and don't describe the composition of any one photo.
"""

PHOTOS_DRAW = """
Reference photos of the subject: {files}. Open them with the Read tool before you draw, and again \
to compare with your result. They are for shape, proportions, colours and marks only: make your \
own picture from the spec, don't trace or copy the composition of any photo.
"""

TEXT = {"type": "string"}
TEXTS = {"type": "array", "items": TEXT}
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "emoji_fits": {"type": "boolean"},
        "fits_why": TEXT,
        "subject": TEXT,
        "view": TEXT,
        "proportions": TEXTS,
        "palette": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["part", "hex"],
                "properties": {"part": TEXT, "hex": TEXT},
            },
        },
        "must_have": TEXTS,
        "not_to_confuse": TEXTS,
        "parts": TEXTS,
        "unsure": TEXTS,
    },
}
SCHEMA["required"] = list(SCHEMA["properties"])


def schema(**properties: dict) -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": list(properties),
    }


BLIND = schema(sees=TEXT, guess=TEXT, also_looks_like=TEXTS, odd=TEXTS)
CHECK = schema(passed={"type": "boolean"}, reason=TEXT, fixes=TEXTS)

# What a drawing may contain. Anything else is reported and the drawing is not used.
TAGS = set(
    "svg g defs path circle ellipse rect line polyline polygon linearGradient radialGradient stop "
    "clipPath mask use title desc".split()
)


# ---------------------------------------------------------------- pictures


def on_paper(im: Image.Image, edge: int) -> Image.Image:
    """`im` on the page colour: transparent art laid over it, a press photo multiplied into it."""
    paper = Image.new("RGB", (edge, edge), PAPER)
    if im.mode == "RGBA":
        im = im.resize((edge, edge), Image.LANCZOS)
        paper.paste(im, (0, 0), im)
        return paper
    return ImageChops.multiply(paper, im.convert("RGB").resize((edge, edge), Image.LANCZOS))


def check_picture(folder: Path) -> None:
    """emoji.svg -> check.png, what the drawing call looks at."""
    drawing = art(folder / "emoji.svg")
    sheet = Image.new("RGB", (1300, 500), PAPER)
    sheet.paste(on_paper(drawing, 480), (10, 10))
    sheet.paste(on_paper(press_emoji.press(drawing, 480), 480), (510, 10))
    for px, y in ((72, 10), (24, 260)):
        sheet.paste(on_paper(drawing, px).resize((230, 230), Image.NEAREST), (1030, y))
    sheet.save(folder / "check.png")
    print("ok: open ./check.png")


def problems(svg: str, parts: list[str]) -> tuple[list[str], list[str]]:
    """(blocking, notes) for one drawing."""
    if "<!" in re.sub(r"<!--.*?-->", "", svg, flags=re.S):
        return ["has a doctype or CDATA"], []
    try:
        root = ET.fromstring(svg)
    except ET.ParseError as e:
        return [f"not valid XML: {e}"], []
    bad, ids = set(), set()
    for el in root.iter():
        tag = str(el.tag).split("}")[-1]
        if tag not in TAGS:
            bad.add(f"<{tag}>")
        for key, value in el.attrib.items():
            key = key.split("}")[-1]
            if key == "id":
                ids.add(value)
            outside = re.search(r"url\(\s*['\"]?(?!['\"]?#)", value)
            if key.startswith("on") or outside or (key == "href" and not value.startswith("#")):
                bad.add(f"{key}={value[:30]}")
    missing = [p for p in parts if p not in ids]
    notes = [f"missing groups: {', '.join(missing)}"] if missing else []
    if root.get("viewBox") != "0 0 512 512":
        notes.append(f"viewBox {root.get('viewBox')}")
    return sorted(bad), notes


# ---------------------------------------------------------------- claude


def environment() -> dict[str, str]:
    """The user's own login: no API key, and nothing inherited from a surrounding session."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("ANTHROPIC_", "CLAUDE", "CT_")) or k == "CLAUDE_CONFIG_DIR"
    }
    account = Path.home() / ".claude-accounts" / "personal"
    if account.is_dir():
        env.setdefault("CLAUDE_CONFIG_DIR", str(account))
    return env


def claude(prompt: str, cwd: str | Path, model: str, cap: str, tools: str, *extra: str) -> dict:
    command = (
        ["claude", "-p", "--model", MODELS[model], "--effort", "medium"]
        + ["--output-format", "json", "--safe-mode", "--strict-mcp-config"]
        + ["--no-session-persistence", "--permission-mode", "dontAsk"]
        + ["--permission-prompts", "none", "--max-budget-usd", cap, "--tools", tools, *extra]
    )
    for last_try in (False, True):
        start = time.time()
        try:
            run = subprocess.run(
                command,
                input=prompt,
                cwd=cwd,
                env=environment(),
                capture_output=True,
                text=True,
                timeout=STALLED,
            )
            break
        except subprocess.TimeoutExpired:
            if last_try:
                raise RuntimeError(f"hung twice for {STALLED} seconds") from None
    try:
        answer = json.loads(run.stdout)
    except ValueError:
        raise RuntimeError((run.stderr or run.stdout or "no output").strip()[:300]) from None
    if answer.get("is_error") or run.returncode:
        raise RuntimeError(str(answer.get("result") or answer.get("subtype"))[:300])
    answer["seconds"] = round(time.time() - start)
    return answer


def stats(answer: dict, model: str) -> dict:
    return {
        "model": model,
        "usd": round(answer.get("total_cost_usd") or 0, 4),
        "seconds": answer["seconds"],
        "turns": answer.get("num_turns"),
        "denied": len(answer.get("permission_denials") or []),
    }


def save(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")


def load(path: Path) -> dict | None:
    return json.loads(path.read_text()) if path.exists() else None


def fill(template: str, **values: str) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: values[m[1]], template)


# ---------------------------------------------------------------- the two steps


def path(e: dict, ending: str) -> Path:
    return OUT / e["calendar"] / f"{e['slug']}.{ending}"


def add_photos(e: dict, photos: Path | None, folder: str | Path, note: str) -> str:
    """Copy the event's reference photos into `folder`; returns what to tell Claude about them."""
    found = sorted(photos.glob(f"{e['slug']}-[0-9].jpg")) if photos else []
    names = [f"photo-{i}.jpg" for i in range(1, len(found) + 1)]
    for source, name in zip(found, names, strict=True):
        shutil.copy(source, Path(folder) / name)
    return fill(note, files=", ".join(f"./{n}" for n in names)) if names else ""


def make_spec(e: dict, model: str, photos: Path | None = None) -> None:
    if path(e, "spec.json").exists():
        return
    prompt = fill(
        SPEC_PROMPT,
        name=e["name"],
        calendar=e["calendar"],
        description=e.get("description") or "none",
        emoji=e.get("emoji") or "none",
    )
    with tempfile.TemporaryDirectory(prefix="event-art-") as tmp:
        note = add_photos(e, photos, tmp, PHOTOS_SPEC)
        tools, allowed = ("Read", ["--allowedTools", "Read"]) if note else ("", [])
        cap = SPEC_PHOTOS_CAP if note else SPEC_CAP
        answer = claude(
            prompt + note, tmp, model, cap, tools, *allowed, "--json-schema", json.dumps(SCHEMA)
        )
    if not answer.get("structured_output"):
        raise RuntimeError("no spec came back")
    path(e, "spec.json").parent.mkdir(parents=True, exist_ok=True)
    save(path(e, "spec.json"), {"spec": answer["structured_output"], "stats": stats(answer, model)})


def attempt_svg(e: dict, number: int) -> Path:
    return path(e, f"{number}.svg")


def make_drawing(
    e: dict, spec: dict, model: str, number: int, fixes: list[str], photos: Path | None = None
) -> dict:
    """Draw attempt `number` and return its record."""
    wanted = {k: v for k, v in spec.items() if k not in ("emoji_fits", "fits_why")}
    feedback = ""
    if fixes:
        feedback = "\nAn earlier drawing by someone else was rejected. Avoid its faults:\n"
        feedback += "\n".join(f"- {f}" for f in fixes) + "\n"
    prompt = fill(
        DRAW_PROMPT,
        name=e["name"],
        spec=json.dumps(wanted, indent=1, ensure_ascii=False),
        feedback=feedback,
    )
    with tempfile.TemporaryDirectory(prefix="event-art-") as folder:
        tmp = Path(folder)
        prompt += add_photos(e, photos, tmp, PHOTOS_DRAW)
        script = tmp / "render"
        script.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).resolve()}" --check "{tmp}"\n'
        )
        script.chmod(0o755)
        answer = claude(
            prompt, tmp, model, DRAW_CAP, "Read,Write,Edit,Bash",
            "--allowedTools", "Read", "Write", "Edit", "Bash(./render)",
        )  # fmt: skip
        if not (tmp / "emoji.svg").exists():
            raise RuntimeError("no drawing was saved: " + str(answer.get("result"))[:200])
        svg = (tmp / "emoji.svg").read_text()
    attempt_svg(e, number).write_text(svg)
    blocked, notes = problems(svg, spec["parts"])
    if not blocked:
        try:
            art(attempt_svg(e, number))
        except RuntimeError as err:
            blocked = [str(err)]
    record = {"stats": stats(answer, model), "bytes": len(svg.encode())}
    return record | {"blocked": blocked, "notes": notes}


def check_drawing(e: dict, spec: dict, attempt: dict, number: int, model: str) -> dict:
    """What a fresh pair of eyes sees, then whether that and the picture match the spec."""
    if attempt["blocked"]:
        fixes = [f"The file could not be used: {b}" for b in attempt["blocked"]]
        return {"passed": False, "reason": "the file could not be used", "fixes": fixes}
    drawing = art(attempt_svg(e, number))
    with tempfile.TemporaryDirectory(prefix="event-art-") as folder:
        tmp = Path(folder)
        read = ("Read", "--allowedTools", "Read", "--json-schema")
        on_paper(drawing, 512).save(tmp / "picture.png")
        on_paper(drawing, 48).resize((384, 384), Image.LANCZOS).save(tmp / "small.png")
        first = claude(BLIND_PROMPT, tmp, model, CHECK_CAP, *read, json.dumps(BLIND))
        blind = first.get("structured_output")
        if not blind:
            raise RuntimeError("no description came back")
        on_paper(press_emoji.press(drawing, 480), 480).save(tmp / "print.png")
        prompt = fill(
            CHECK_PROMPT,
            name=e["name"],
            spec=json.dumps(spec, indent=1, ensure_ascii=False),
            blind=json.dumps(blind, indent=1, ensure_ascii=False),
        )
        second = claude(prompt, tmp, model, CHECK_CAP, *read, json.dumps(CHECK))
    if not second.get("structured_output"):
        raise RuntimeError("no verdict came back")
    both = [stats(first, model), stats(second, model)]
    total = {k: round(sum(s[k] or 0 for s in both), 4) for k in ("usd", "seconds", "turns")}
    verdict = second["structured_output"]
    return verdict | {"blind": blind, "stats": {"model": model} | total}


def set_aside(e: dict) -> None:
    """Move everything made for an event to data/event-art/old/<time>/, to start it over."""
    files = [
        f for f in (OUT / e["calendar"]).glob(f"{e['slug']}.*") if f.name.split(".")[0] == e["slug"]
    ]
    if files:
        old = OUT / "old" / time.strftime("%Y%m%d-%H%M%S") / e["calendar"]
        old.mkdir(parents=True, exist_ok=True)
        for f in files:
            f.rename(old / f.name)


def load_record(e: dict) -> dict:
    record = load(path(e, "json")) or {"attempts": []}
    if "attempts" not in record:  # drawn before there was a check: treat it as the first attempt
        shutil.copy(path(e, "svg"), attempt_svg(e, 1))
        record = {"attempts": [record]}
    return record


def finish(e: dict, record: dict, approved: bool) -> None:
    kinds = ("svg", "press.webp", "flat.webp")
    if approved:
        shutil.copy(attempt_svg(e, len(record["attempts"])), path(e, "svg"))
        drawing = art(path(e, "svg"))
        press_emoji.press(drawing, 480).save(path(e, "press.webp"), "WEBP", quality=72, method=6)
        drawing.resize((72, 72), Image.LANCZOS).save(path(e, "flat.webp"), "WEBP", lossless=True)
    else:
        for kind in kinds:
            path(e, kind).unlink(missing_ok=True)
    save(path(e, "json"), record | {"status": "approved" if approved else "rejected"})


def make(e: dict, args: argparse.Namespace) -> None:
    """Take one event as far as it goes: skipped, approved or rejected. Saves after every call."""

    def say(text: str) -> None:
        print(f"{e['slug']}: {text}", flush=True)

    if not path(e, "spec.json").exists():
        make_spec(e, args.spec_model, args.photos)
        say("spec done")
    spec = load(path(e, "spec.json"))["spec"]
    if spec["emoji_fits"]:
        return
    record = load_record(e)
    attempts = record["attempts"]
    # one that a person sent back goes straight to the stronger model
    models = [args.redraw_model if "asked" in record else args.draw_model, args.redraw_model]
    while "status" not in record:
        last = attempts[-1] if attempts else None
        if last and not args.verify and not last["blocked"]:
            return finish(e, record, True)
        if last and "check" not in last:
            last["check"] = check_drawing(e, spec, last, len(attempts), args.check_model)
            save(path(e, "json"), record)
            say(("passed: " if last["check"]["passed"] else "failed: ") + last["check"]["reason"])
        if attempts and attempts[-1]["check"]["passed"]:
            return finish(e, record, True)
        if attempts and "proportions" not in spec:  # an old spec: start over with a new one
            set_aside(e)
            return make(e, args)
        if len(attempts) >= len(models):
            return finish(e, record, False)
        fixes = record.get("asked", []) + (attempts[-1]["check"]["fixes"] if attempts else [])
        model = models[len(attempts)]
        attempts.append(make_drawing(e, spec, model, len(attempts) + 1, fixes, args.photos))
        save(path(e, "json"), record)
        say(f"drawn by {model}")


# ---------------------------------------------------------------- choosing and reporting


def drawn_calendars(folder: Path) -> list[Path]:
    """The calendar folders in data/event-art or seed/art (not old/ or anything hidden)."""
    return sorted(p for p in folder.glob("[a-z]*") if p.is_dir() and p.name != "old")


def load_choices() -> dict[str, dict]:
    return load(OUT / CHOICES) or {}


def seed_rows(calendar: str) -> list[dict]:
    file = ROOT / "seed" / ("events.json" if calendar == "events" else f"calendars/{calendar}.json")
    if not file.exists():
        sys.exit(f"no such seed file: {file.relative_to(ROOT)}")
    data = json.loads(file.read_text())
    return data if isinstance(data, list) else data["events"]


def seed_events(calendar: str) -> list[dict]:
    # the same name twice in a calendar is the same subject, so it shares one picture
    found = {}
    for row in seed_rows(calendar):
        slug = slugify(row["name"])
        found.setdefault(slug, row | {"calendar": calendar, "slug": slug})
    return list(found.values())


def is_done(e: dict) -> bool:
    """Drawn (or given up on), or its emoji is right as it is. Published drawings count too:
    data/event-art is not in git, so another checkout only has those."""
    if "status" in (load(path(e, "json")) or {}):
        return True
    spec = load(path(e, "spec.json"))
    if spec and spec["spec"]["emoji_fits"]:
        return True
    return (PUBLISHED / e["calendar"] / f"{e['slug']}.svg").exists()


def days_until(e: dict, today: date) -> int:
    """Days to the event's next turn, near enough for sorting (every month has 31)."""
    return ((e["month"] - today.month) * 31 + e["day"] - today.day) % (12 * 31)


def backfill(calendars: list[str], today: date) -> list[dict]:
    """Every event still to be drawn, the half-done first and then the soonest."""
    rows = [e for c in calendars for e in seed_events(c) if not is_done(e)]
    return sorted(rows, key=lambda e: (not path(e, "spec.json").exists(), days_until(e, today)))


def choose(args: argparse.Namespace) -> list[dict]:
    if args.backfill:
        names = [args.calendar] if args.calendar else list(DRAWN)
        rows = backfill(names, date.today())
    elif args.pilot:
        rows = []
        for calendar, names in PILOT.items():
            by_slug = {e["slug"]: e for e in seed_events(calendar)}
            rows += [by_slug[slugify(name)] for name in names]
    elif args.flagged:
        flagged = {name for name, choice in load_choices().items() if "redo" in choice}
        rows = [
            e
            for calendar in sorted({name.split("/")[0] for name in flagged})
            for e in seed_events(calendar)
            if f"{calendar}/{e['slug']}" in flagged
        ]
    else:
        rows = seed_events(args.calendar)
    if args.emoji:
        wanted = emoji.normalize(args.emoji)
        rows = [e for e in rows if emoji.normalize(e.get("emoji")) == wanted]
    if args.names:
        rows = [e for e in rows if any(n.lower() in e["name"].lower() for n in args.names)]
    if args.pilot or args.flagged:
        return rows
    if args.backfill:
        print(f"{len(rows)} events still to draw, taking {min(args.limit, len(rows))}")
    return rows[: args.limit]


def overview(rows: list[dict]) -> None:
    """One row per event: the version it replaced (if any), the latest, that printed, and small."""
    lines = []
    for e in rows:
        record = load(path(e, "json"))
        if not record or not record.get("attempts") or record["attempts"][-1]["blocked"]:
            continue
        older = sorted((OUT / "old").glob(f"*/{e['calendar']}/{e['slug']}.1.svg"))[-1:]
        older += [attempt_svg(e, n) for n in range(1, len(record["attempts"]))]
        lines.append((e, record, older[-1] if older else None))
    for old in OUT.glob("overview*.png"):
        old.unlink()
    pages = [lines[i : i + PER_PAGE] for i in range(0, len(lines), PER_PAGE)]
    for number, page in enumerate(pages, 1):
        overview_page(page, OUT / f"overview-{number:02d}.png")
    if pages:
        print(f"Replaced version, latest, printed, small: {len(pages)} x {OUT}/overview-NN.png")


def overview_page(lines: list[tuple], out: Path) -> None:
    edge, label = 240, 26
    sheet = Image.new("RGB", (edge * 3 + 130, (edge + label) * len(lines)), PAPER)
    draw, font = ImageDraw.Draw(sheet), ImageFont.load_default(15)
    for i, (e, record, before) in enumerate(lines):
        y = i * (edge + label)
        title = f"{e['name']}: {record.get('status', 'not checked')}"
        draw.text((8, y + 5), title, fill=(40, 40, 40), font=font)
        y += label
        if before:
            try:
                sheet.paste(on_paper(art(before), edge), (0, y))
            except RuntimeError:
                pass  # the earlier attempt could not be drawn at all
        drawing = art(attempt_svg(e, len(record["attempts"])))
        sheet.paste(on_paper(drawing, edge), (edge, y))
        sheet.paste(on_paper(press_emoji.press(drawing, 480), edge), (edge * 2, y))
        sheet.paste(on_paper(drawing, 72), (edge * 3 + 25, y + 30))
        sheet.paste(on_paper(drawing, 24), (edge * 3 + 49, y + 130))
    sheet.save(out)


def report(rows: list[dict]) -> None:
    costs: dict[str, list[float]] = {}
    rejected = []
    print(f"\n{'event':30}{'step':16}{'usd':>6}{'sec':>5}  notes")
    for e in rows:
        spec, record = load(path(e, "spec.json")), load(path(e, "json")) or {}
        steps = []
        if spec:
            fits = spec["spec"]["emoji_fits"]
            why = f"{e.get('emoji')} fits: {spec['spec']['fits_why']}" if fits else ""
            steps.append(("spec", spec["stats"], why))
        for a in record.get("attempts", []):
            steps.append(("drawing", a["stats"], "; ".join(a["blocked"] + a["notes"])))
            check = a.get("check")
            if check:
                verdict = "passed" if check["passed"] else "FAILED"
                steps.append(("check", check.get("stats"), f"{verdict}: {check['reason']}"))
        for step, s, note in steps:
            s = s or {"model": "-", "usd": 0, "seconds": 0}
            label = f"{step} {s['model']}"
            costs.setdefault(label, []).append(s["usd"])
            print(f"{e['slug'][:29]:30}{label:16}{s['usd']:6.2f}{s['seconds']:5}  {note}")
        if record.get("status") == "rejected":
            rejected.append(e["name"])
    for label, usd in costs.items():
        print(f"{label}: {len(usd)} done, average ${sum(usd) / len(usd):.2f} at API prices")
    if rejected:
        print(f"Rejected twice, keeping their emoji ({len(rejected)}): {', '.join(rejected)}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("names", nargs="*", help="only events whose name contains one of these")
    ap.add_argument("--backfill", action="store_true", help="the next events without a drawing")
    ap.add_argument("--dry-run", action="store_true", help="list the events, draw nothing")
    ap.add_argument("--pilot", action="store_true", help="the fixed set of 13 test events")
    ap.add_argument("--calendar", help="a file in seed/calendars, or `events` for the library")
    ap.add_argument("--emoji", help="only events with this key emoji")
    ap.add_argument("--limit", type=int, default=20, help="at most this many events (default 20)")
    ap.add_argument("--spec-model", choices=MODELS, default="opus")
    ap.add_argument("--draw-model", choices=MODELS, default="sonnet")
    ap.add_argument("--redraw-model", choices=MODELS, default="opus")
    ap.add_argument("--check-model", choices=MODELS, default="opus")
    ap.add_argument("--verify", action="store_true", help="have Claude judge and redraw (slow)")
    ap.add_argument("--flagged", action="store_true", help="redo what review_art.py marked")
    ap.add_argument("--redo", action="store_true", help="start the named events over")
    ap.add_argument("--photos", type=Path, help="folder with reference photos, <slug>-1.jpg ...")
    ap.add_argument("--at-once", type=int, default=6)
    ap.add_argument("--check", type=Path, help=argparse.SUPPRESS)  # the drawing call's ./render
    args = ap.parse_args()
    if args.check:
        check_picture(args.check)
        return 0
    if [args.pilot, bool(args.calendar or args.backfill), args.flagged].count(True) != 1:
        ap.error("give one of --backfill, --calendar, --pilot and --flagged")
    if args.limit < 1:
        ap.error("--limit must be at least 1")
    if args.redo and (args.backfill or not args.names):
        ap.error("--redo needs at least one name, and not --backfill")
    rows = choose(args)
    if not rows:
        sys.exit("no events match")
    if args.dry_run:
        for e in rows:
            state = "half done" if path(e, "spec.json").exists() else ""
            day = f"{e['month']:02}-{e['day']:02}"
            print(f"{day}  {e.get('emoji') or ' '}  {e['calendar']}/{e['slug']}  {state}".rstrip())
        return 0
    for tool in ("claude", "rsvg-convert"):
        if not shutil.which(tool):
            sys.exit(f"{tool} is not on the PATH (run this inside `nix develop`)")
    if args.redo:
        for e in rows:
            set_aside(e)
    if args.flagged:
        choices = load_choices()
        for e in rows:
            why = choices.pop(f"{e['calendar']}/{e['slug']}")["redo"]
            set_aside(e)
            path(e, "json").parent.mkdir(parents=True, exist_ok=True)
            save(path(e, "json"), {"attempts": [], "asked": [why] if why else []})
        save(OUT / CHOICES, choices)
    failed = []
    in_a_row = 0
    stop = threading.Event()

    def whole(e):
        nonlocal in_a_row
        if stop.is_set():
            return
        try:
            make(e, args)
            in_a_row = 0
        except Exception as err:  # one failure must not stop the others
            failed.append(e["slug"])
            in_a_row += 1
            if in_a_row >= GIVE_UP:
                stop.set()
            print(f"{e['slug']}: ERROR {err}", flush=True)

    print(f"{len(rows)} events, {args.at_once} at a time", flush=True)
    with ThreadPoolExecutor(args.at_once) as pool:
        list(pool.map(whole, rows))
    report(rows)
    if len(rows) <= OVERVIEW_MAX:
        overview(rows)
    if stop.is_set():
        print(f"\nStopped early: {GIVE_UP} errors in a row, perhaps a usage limit (see above).")
    if failed:
        print(f"\n{len(failed)} stopped on an error; run the same command again to continue them.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
