"""Look through the event drawings in the browser and mark the ones to redo.

    uv run --group press python scripts/review_art.py            # then open the printed address

Choices are saved at once to data/event-art/choices.json:
  redo        drawn again, with your note as advice, by `draw_events.py --flagged`; until then
              `publish_art.py` keeps it off the site
  use anyway  published although the check rejected it
The newest drawings come first; a redrawn one counts as new.
"Not on the site yet" shows what you have not published since it was drawn.
Reload the page to see new drawings; it can stay open while draw_events.py runs. Only this
computer can open it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import draw_events  # noqa: E402

LOCK = threading.Lock()
TYPES = {".svg": "image/svg+xml", ".webp": "image/webp"}

PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Event drawings</title>
<meta name="viewport" content="width=device-width">
<style>
body { font: 15px system-ui, sans-serif; background: #f0ede6; color: #2a2622; margin: 0 }
header { position: sticky; top: 0; background: #f7f5f0; padding: .7rem 1rem; display: flex;
  gap: .8rem; flex-wrap: wrap; align-items: center; border-bottom: 1px solid #2a262244; z-index: 1 }
main { display: grid; grid-template-columns: repeat(auto-fill, minmax(270px, 1fr)); gap: 1rem;
  padding: 1rem }
article { background: #f7f5f0; padding: .7rem; border: 2px solid transparent;
  content-visibility: auto; contain-intrinsic-size: 270px 280px }
article.redo { border-color: #b3372b } article.use { border-color: #3b7a4a }
.pics { display: grid; grid-template-columns: 1fr 1fr; gap: .5rem; height: 130px }
.pics img { width: 100%; height: 130px; object-fit: contain; mix-blend-mode: multiply }
h2 { font-size: 1rem; margin: .5rem 0 .2rem } p { margin: .2rem 0; font-size: .8rem }
button, input, select { font: inherit; padding: .25rem .5rem } .note { width: 100%;
  box-sizing: border-box; margin-top: .4rem } [hidden] { display: none !important }
</style>
<header><strong>Event drawings</strong>
<select id="calendar" aria-label="Calendar"><option value="">All calendars</option></select>
<select id="show" aria-label="Show"><option value="">Everything</option>
<option value="new">Not on the site yet</option>
<option value="approved">Approved</option><option value="rejected">Rejected by the check</option>
<option value="redrawn">Needed a redraw</option>
<option value="marked">Marked by you</option></select>
<select id="sort" aria-label="Order"><option value="newest">Newest first</option>
<option value="oldest">Oldest first</option>
<option value="">Calendar order</option></select>
<input id="find" type="search" placeholder="Name" aria-label="Name">
<span id="count"></span></header>
<main></main>
<script>
const main = document.querySelector('main'), $ = id => document.getElementById(id);
const el = (tag, props) => Object.assign(document.createElement(tag), props);
let cards = [];
async function save(item, choice) {
  const r = await fetch('/choice', {method: 'POST', headers: {'content-type': 'application/json'},
    body: JSON.stringify({name: item.name, choice})}).catch(() => null);
  if (!r || !r.ok) { alert('Not saved. Is review_art.py still running?'); return false }
  item.choice = choice; return true;
}
function card(item) {
  const box = el('article', {}), pics = el('div', {className: 'pics'});
  for (const src of [item.svg, item.press]) if (src)
    pics.append(el('img', {src: '/file/' + src, loading: 'lazy', alt: ''}));
  const redo = el('button', {type: 'button'}), use = el('button', {type: 'button'});
  const note = el('input', {className: 'note', placeholder: 'What should change? (optional)',
    value: item.choice.redo || ''});
  note.setAttribute('aria-label', 'What should change in ' + item.title);
  const paint = () => {
    const r = 'redo' in item.choice, u = !!item.choice.use;
    box.className = r ? 'redo' : u ? 'use' : '';
    redo.textContent = r ? 'Marked for redo (undo)' : 'Redo';
    use.textContent = u ? 'Will be used (undo)' : 'Use anyway';
    note.hidden = !r; use.hidden = item.status !== 'rejected' || r;
  };
  redo.onclick = async () => { const on = !('redo' in item.choice);
    if (await save(item, on ? {redo: note.value} : {})) { paint(); if (on) note.focus() } };
  use.onclick = async () => { if (await save(item, item.choice.use ? {} : {use: true})) paint() };
  note.onchange = () => save(item, {redo: note.value});
  box.append(pics, el('h2', {textContent: item.title}),
    el('p', {textContent: `${item.calendar} · ${item.status} · instead of ${item.emoji}`}),
    el('p', {textContent: item.reason}), redo, ' ', use, note);
  paint(); return box;
}
function filter() {
  const show = $('show').value, find = $('find').value.toLowerCase(); let n = 0;
  for (const [item, box] of cards) {
    const ok = (!$('calendar').value || item.calendar === $('calendar').value)
      && item.title.toLowerCase().includes(find)
      && (!show || item.status === show || (show === 'new' && item.new)
        || (show === 'redrawn' && item.attempts > 1)
        || (show === 'marked' && Object.keys(item.choice).length));
    box.hidden = !ok; n += ok;
  }
  $('count').textContent = `${n} of ${cards.length}`;
}
function sort() {
  const way = {newest: -1, oldest: 1}[$('sort').value] || 0;
  // a stable sort of a copy: `cards` itself stays in calendar order
  main.append(...[...cards].sort(([a], [b]) => way * (a.drawn - b.drawn)).map(c => c[1]));
}
fetch('/items').then(r => r.json()).then(items => {
  for (const c of new Set(items.map(i => i.calendar)))
    $('calendar').append(el('option', {textContent: c, value: c}));
  cards = items.map(i => [i, card(i)]); sort(); filter();
});
for (const id of ['calendar', 'show', 'find']) $(id).oninput = filter;
$('sort').oninput = () => { sort(); scrollTo(0, 0) };
</script></html>
"""


def items() -> list[dict]:
    choices, out = draw_events.load_choices(), []
    for folder in draw_events.drawn_calendars(draw_events.OUT):
        for e in draw_events.seed_events(folder.name):
            record = draw_events.load(draw_events.path(e, "json"))
            if not record or "status" not in record:
                continue
            name, last = f"{folder.name}/{e['slug']}", record["attempts"][-1]
            press = draw_events.path(e, "press.webp")
            svg = draw_events.attempt_svg(e, len(record["attempts"]))
            live = ROOT / "seed" / "art" / f"{name}.svg"
            out.append(
                {
                    "name": name,
                    "calendar": folder.name,
                    "title": e["name"],
                    "emoji": e.get("emoji", ""),
                    "status": record["status"],
                    "attempts": len(record["attempts"]),
                    "reason": last.get("check", {}).get("reason", ""),
                    "new": not live.exists() or live.read_bytes() != svg.read_bytes(),
                    "drawn": svg.stat().st_mtime,
                    "svg": f"{name}.{len(record['attempts'])}.svg" if not last["blocked"] else "",
                    "press": f"{name}.press.webp" if press.exists() else "",
                    "choice": choices.get(name, {}),
                }
            )
    return out


def choose(name: object, choice: object) -> bool:
    """Save one choice; an empty one clears it. False when it makes no sense."""
    if not isinstance(name, str) or name not in {i["name"] for i in items()}:
        return False
    if choice not in ({}, {"use": True}) and not (
        isinstance(choice, dict) and list(choice) == ["redo"] and isinstance(choice["redo"], str)
    ):
        return False
    with LOCK:
        choices = draw_events.load_choices()
        choices.pop(name, None)
        if choice:
            choices[name] = choice
        file = draw_events.OUT / draw_events.CHOICES
        draw_events.save(file.with_suffix(".new"), choices)
        os.replace(file.with_suffix(".new"), file)
    return True


class Handler(BaseHTTPRequestHandler):
    def send(self, body: bytes, kind: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.send_header("cache-control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def ours(self) -> bool:
        """Refuse other names for this address, so another website can't reach it."""
        port = self.server.server_address[1]
        return self.headers.get("host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def do_GET(self) -> None:
        where = unquote(urlsplit(self.path).path)
        if not self.ours():
            return self.send(b"wrong host", "text/plain", 403)
        if where == "/":
            return self.send(PAGE.encode(), "text/html; charset=utf-8")
        if where == "/items":
            return self.send(json.dumps(items()).encode(), "application/json")
        file = (draw_events.OUT / where.removeprefix("/file/")).resolve()
        inside = file.is_relative_to(draw_events.OUT.resolve())
        if where.startswith("/file/") and inside and file.suffix in TYPES and file.is_file():
            return self.send(file.read_bytes(), TYPES[file.suffix])
        self.send(b"not found", "text/plain", 404)

    def do_POST(self) -> None:
        # a JSON body can't be sent here by another site's page without asking first
        if not self.ours() or self.headers.get("content-type") != "application/json":
            return self.send(b"no", "text/plain", 403)
        try:
            data = json.loads(self.rfile.read(min(int(self.headers["content-length"]), 10_000)))
            ok = self.path == "/choice" and choose(data.get("name"), data.get("choice"))
        except (ValueError, TypeError, AttributeError):
            ok = False
        self.send(b"ok" if ok else b"no", "text/plain", 200 if ok else 400)

    def log_message(self, *args: object) -> None:
        pass


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Review the drawings at http://127.0.0.1:{args.port}/ (Ctrl+C stops)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
