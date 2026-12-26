"""`ct` command line: run the server, seed and tidy the library, manage admins, read claims."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from cyclopts import App

from . import dates, db, emoji, services
from .config import settings

SEED = Path(__file__).resolve().parent.parent / "seed"

app = App(name="ct", help="celebratetoday.app administration.")
admin = App(name="admin", help="Admin and ban flags on user accounts.")
events_app = App(name="events", help="Event library: review queue, takedowns, listing.")
claims = App(name="claims", help="Copyright / trademark / abuse claims inbox.")
calendars_app = App(name="calendar", help="Calendar takedowns and listing.")
translations_app = App(
    name="translations", help="Event text in other languages: trusted imports (approved)."
)
translate_app = App(
    name="translate", help="Machine translations of the site library (seed/translations/machine/)."
)
ui_app = App(name="ui", help="Interface text in other languages (seed/translations/ui/).")
moving_app = App(name="moving", help="Days on another date each year (seed/moving.json).")
wikidata_app = App(
    name="wikidata", help="Observances from Wikidata (scripts/wikidata_observances.py)."
)
sources_app = App(name="sources", help="Where to read more about an event (seed/sources.json).")
for sub in (admin, events_app, claims, calendars_app, translations_app, translate_app, ui_app,
            moving_app, wikidata_app, sources_app):  # fmt: skip
    app.command(sub)


def _conn():
    db.init_db()
    return db.connect()


@app.command
def serve(
    host: str = "127.0.0.1",
    port: int = 8000,
    reload: bool = False,
    debug: bool = False,
) -> None:
    """Run the web server (uvicorn). Always one worker."""
    import os

    import uvicorn

    if debug:
        os.environ["CT_DEBUG"] = "1"
        settings.debug = True
    db.init_db()
    uvicorn.run(
        "celebratetoday.app:app",
        host=host,
        port=port,
        reload=reload,
        workers=1,
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("CT_TRUSTED_PROXIES", "127.0.0.1"),
        reload_dirs=[str(Path(__file__).parent)] if reload else None,
    )


@app.command
def init_db() -> None:
    """Create the database and tables if missing."""
    db.init_db()
    print(f"database ready at {settings.db_path}")


@app.command
def backup(dest: Path | None = None, keep: int = 48) -> None:
    """Snapshot the database."""
    if not settings.db_path.exists():
        sys.exit(f"no database at {settings.db_path}")
    print(db.backup(dest, keep=keep))


@app.command
def stats() -> None:
    """Counts of users, events, calendars and claims."""
    with _conn() as conn:
        for k, v in services.stats(conn).items():
            print(f"{k:>15}: {v}")


# ---------------------------------------------------------------- admin


@admin.command
def grant(acct: str) -> None:
    """Make user@instance an admin (they must have logged in once)."""
    with _conn() as conn:
        u = services.set_admin(conn, acct, True)
    print(f"{u['acct']} is now an admin" if u else f"no user {acct} (log in once first)")


@admin.command
def revoke(acct: str) -> None:
    """Take admin rights away from user@instance."""
    with _conn() as conn:
        u = services.set_admin(conn, acct, False)
    print(f"{u['acct']} is no longer an admin" if u else f"no user {acct}")


@admin.command
def ban(acct: str, unban: bool = False) -> None:
    """Ban (or --unban) a user: blocks login and hides their events and calendars."""
    with _conn() as conn:
        u = services.set_banned(conn, acct, not unban)
    print(f"{u['acct']} {'unbanned' if unban else 'banned'}" if u else f"no user {acct}")


@admin.command
def users(limit: int = 100) -> None:
    """List users with usage. Flags: A=admin B=banned."""
    with _conn() as conn:
        rows = conn.execute(
            """SELECT u.*, (SELECT COUNT(*) FROM events e WHERE e.owner_id = u.id) AS events,
                      (SELECT COUNT(*) FROM calendars c WHERE c.owner_id = u.id) AS calendars
               FROM users u ORDER BY last_login_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    for u in rows:
        flags = ("A" if u["is_admin"] else "-") + ("B" if u["banned"] else "-")
        print(
            f"{u['acct']:<40} {flags} events={u['events']:<4} calendars={u['calendars']:<3} "
            f"last={u['last_login_at']}"
        )


# ---------------------------------------------------------------- events


def _fmt_event(e: dict) -> str:
    flags = (
        ("H" if e["hidden"] else "-")
        + ("E" if not e["emoji"] else "-")
        + ("T" if not e["tags"] else "-")
    )
    return (
        f"#{e['id']:<6} {e['status']:<8} {flags} {dates.key(e['month'], e['day'])} {e['scope']:<3} "
        f"{e['emoji'] or '·'} {e['name'][:50]!r} [{e['tags']}]"
    )


@events_app.command(name="list")
def events_list(
    status: str = "",
    q: str = "",
    tag: str = "",
    untagged: bool = False,
    limit: int = 50,
) -> None:
    """List events. Flags: H=hidden E=no emoji T=no tags."""
    where, params = ["1=1"], []
    if status:
        where.append("e.status = ?")
        params.append(status)
    if q:
        where.append("e.name LIKE ?")
        params.append(f"%{q}%")
    if tag:
        where.append("(' ' || e.tags || ' ') LIKE ?")
        params.append(f"% {tag} %")
    if untagged:
        where.append("e.tags = ''")
    with _conn() as conn:
        rows = conn.execute(
            services.EVENT_SELECT + " WHERE " + " AND ".join(where) + " ORDER BY e.id DESC LIMIT ?",
            [*params, limit],
        ).fetchall()
    for e in rows:
        print(_fmt_event(e))


@events_app.command
def queue() -> None:
    """Events waiting for public-library approval."""
    with _conn() as conn:
        rows = services.review_queue(conn)
    for e in rows:
        print(_fmt_event(e))
    print(f"({len(rows)} pending)")


@events_app.command
def approve(event_id: int) -> None:
    """Approve an event into the public library."""
    with _conn() as conn:
        print(_fmt_event(services.review_event(conn, None, event_id, True)))


@events_app.command
def reject(event_id: int, note: str = "") -> None:
    """Reject a submission (it stays the owner's private event)."""
    with _conn() as conn:
        print(_fmt_event(services.review_event(conn, None, event_id, False, note)))


@events_app.command
def hide(event_id: int, unhide: bool = False) -> None:
    """Take an event down everywhere (or --unhide). The owner still sees it, flagged."""
    with _conn() as conn:
        e = services.set_event_hidden(conn, event_id, not unhide)
    print(_fmt_event(e) if e else "not found")


# ---------------------------------------------------------------- seed / enrich


@app.command(name="import")
def import_(path: Path, status: str = "public") -> None:
    """Load events from a seed JSON (a list of {name, emoji, month, day, ...}). Idempotent:
    existing events (same name and day) are skipped, so it can be re-run safely; a seed
    description fills an empty one on the existing curated event."""
    rows = json.loads(path.read_text())
    added = skipped = 0
    with _conn() as conn:
        for r in rows:
            try:
                services.create_event(conn, None, r, source=r.get("source", "seed"), status=status)
                added += 1
            except services.InputError as exc:
                skipped += 1
                if "already exists" not in str(exc):
                    print(f"skipped {r.get('name')!r}: {exc}")
                elif r.get("description"):
                    # an update of the seed: fill the description of the existing event
                    conn.execute(
                        "UPDATE events SET description = ? WHERE name = ? AND month = ? AND day = ?"
                        " AND owner_id IS NULL AND description = ''",
                        (services.clean_text(r["description"], services.DESCRIPTION_MAX),
                         r["name"], r["month"], r["day"]),
                    )  # fmt: skip
        services.ensure_international(conn)
    print(f"imported {added}, skipped {skipped}")


@app.command
def export(path: Path) -> None:
    """Write every public event as seed JSON (name, emoji, date, scope, tags, ...)."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT name, emoji, month, day, year, scope, also_in, tags, description, url, links,"
            " source FROM events WHERE status = 'public' ORDER BY month, day, name"
        ).fetchall()
    for r in rows:  # several countries or links go in the one field, as `ct import` reads them
        r["scope"] = " ".join(services.countries_of(r))
        r["url"] = urls if len(urls := services.links_of(r)) > 1 else r["url"]
        del r["also_in"], r["links"]
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n")
    print(f"wrote {len(rows)} events to {path}")


@moving_app.command(name="import")
def moving_import(path: Path) -> None:
    """Date the library's moving days (Easter, the third Monday of January) for every year in
    `moving.YEARS`. Run it after `ct import` and before the calendars; re-running is safe."""
    with _conn() as conn:
        changed, missing = services.import_moving(conn, json.loads(path.read_text()))
    print(f"{changed} moving days updated, {len(missing)} not in the library")
    for r in missing:
        print(f"  missing: {r['name']} ({r['month']:02}-{r['day']:02})")


@wikidata_app.command(name="import")
def wikidata_import(path: Path) -> None:
    """Load seed/wikidata/observances.json into the library (new events, links to existing
    ones, popularity). Then run `ct curate` and `ct translations import
    seed/translations/wikidata.json`."""
    spec = json.loads(path.read_text())
    with _conn() as conn:
        out = services.import_wikidata(conn, spec)
    print(", ".join(f"{k} {v}" for k, v in out.items()))


@sources_app.command(name="import")
def sources_import(path: Path) -> None:
    """Load what event pages list under Sources from seed/sources.json. Import the events and
    calendars first; re-running is safe. The file wins: what isn't in it is removed."""
    spec = json.loads(path.read_text())
    with _conn() as conn:
        out = services.import_sources(conn, spec)
    print(
        f"sources: {out['events']} events have them, {out['changed']} changed,"
        f" {out['missing']} rows for events not in the library"
    )


@app.command
def curate(rebuild: bool = False) -> None:
    """Sort the public library into International Days (worldwide events) and one calendar per
    country (events scoped to it), skipping what `services.EXCLUDE_FROM_*` leaves out.
    Makes missing calendars and renames the pre-2026-12-22 ones (Official, US Days, "<Country>
    Public Holidays"). Re-run after tagging or importing. --rebuild empties International first."""
    with _conn() as conn:
        added = services.fill_site_calendars(conn, rebuild=rebuild)
    for slug, n in sorted(added.items(), key=lambda kv: -kv[1]):
        print(f"{slug}: +{n}")
    print(f"filed {sum(added.values())} events into {len(added)} calendars")


@app.command
def enrich(batch: Path, apply: bool = False) -> None:
    """Apply LLM-proposed tags/emoji from a JSON file of {id, tags, emoji?} rows.
    Dry run by default: prints what would change. --apply writes it."""
    rows = json.loads(batch.read_text())
    changed = 0
    with _conn() as conn:
        for r in rows:
            e = services.get_event(conn, int(r["id"]))
            if not e:
                continue
            tags = services.clean_tags(r.get("tags", ""))
            new_emoji = emoji.normalize(r.get("emoji", "")) or ""
            if tags == e["tags"] and (not new_emoji or new_emoji == e["emoji"]):
                continue
            changed += 1
            print(
                f"#{e['id']} {e['name'][:45]!r}: [{e['tags']}] {e['emoji']} -> "
                f"[{tags}] {new_emoji or e['emoji']}"
            )
            if apply:
                services.admin_set_tags(conn, e["id"], tags, new_emoji)
    print(
        f"{changed} of {len(rows)} change{'' if changed == 1 else 's'}"
        f"{'' if apply else ' (dry run)'}"
    )


@app.command
def describe(batch: Path, apply: bool = False, overwrite: bool = False) -> None:
    """Apply LLM-written descriptions from a JSON file of {id, description} rows.
    Only fills events without one unless --overwrite. Dry run by default; --apply writes."""
    rows = json.loads(batch.read_text())
    changed = 0
    with _conn() as conn:
        for r in rows:
            e = services.get_event(conn, int(r["id"]))
            if not e or (e["description"] and not overwrite):
                continue
            changed += 1
            print(f"#{e['id']} {e['name'][:40]!r}: {r['description']}")
            if apply:
                services.admin_set_description(conn, e["id"], r["description"], overwrite=overwrite)
    print(
        f"{changed} of {len(rows)} description{'' if changed == 1 else 's'}"
        f"{'' if apply else ' (dry run)'}"
    )


# ---------------------------------------------------------------- calendars


@calendars_app.command(name="import")
def calendar_import(path: Path) -> None:
    """Create or update a curated, listed calendar from a spec JSON (see seed/calendars/).
    New events become public library events; re-running is safe."""
    with _conn() as conn:
        c, created, added = services.import_calendar_spec(conn, json.loads(path.read_text()))
    print(f"{c['title']}: {created} new events, {added} added to the calendar (id {c['id']})")


@calendars_app.command(name="hide")
def calendar_hide(calendar_id: int, unhide: bool = False) -> None:
    """Take a public calendar down (or --unhide)."""
    with _conn() as conn:
        c = services.set_calendar_hidden(conn, calendar_id, not unhide)
    print(f"#{c['id']} {services.calendar_url(c)} hidden={c['hidden']}" if c else "not found")


@calendars_app.command(name="list")
def calendar_list(public: bool = False, limit: int = 50) -> None:
    """List calendars. Flags: P=public H=hidden, then L=listed R=listing in review X=declined."""
    with _conn() as conn:
        rows = conn.execute(
            services.CALENDAR_SELECT
            + (" WHERE c.is_public = 1" if public else "")
            + " ORDER BY c.updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    for c in rows:
        flags = ("P" if c["is_public"] else "-") + ("H" if c["hidden"] else "-")
        flags += {"listed": "L", "pending": "R", "rejected": "X"}.get(c["listing"], "-")
        print(f"#{c['id']:<5} {flags} {services.calendar_url(c):<60} events={c['event_count']}")


# ---------------------------------------------------------------- translations


@translations_app.command(name="import")
def translations_import(*paths: Path) -> None:
    """Load names from a trusted source (seed/translations/*.json) as approved translations.
    Import the calendars first; re-running is safe and keeps translations people approved."""
    for path in paths:
        with _conn() as conn:
            res = services.import_translations(conn, json.loads(path.read_text()))
        print(
            f"{path.name}: {len(res['saved'])} saved, {len(res['same'])} unchanged,"
            f" {len(res['kept'])} kept (approved from another source),"
            f" {len(res['missing'])} for events not in the library,"
            f" {len(res['unsupported'])} in languages the site isn't offered in"
        )
        for name in sorted({(r["name"], r["month"], r["day"]) for r in res["missing"]})[:20]:
            print(f"  missing: {name[0]} ({name[2]}.{name[1]})")


@app.command(name="load-seeds")
def load_seeds(seed: Path = SEED, force: bool = False) -> None:
    """Bring the database up to date with the curated files the release ships: calendar specs
    that changed since the last run (--force: all of them), then the sources, trusted names and
    machine translations. Every deploy runs it (tasks.py)."""
    record = settings.data_dir / "loaded-seeds.json"
    loaded = json.loads(record.read_text()) if record.exists() else {}
    for path in sorted((seed / "calendars").glob("*.json")):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if force or loaded.get(path.name) != digest:
            calendar_import(path)
            loaded[path.name] = digest
            tmp = record.with_suffix(".tmp")
            tmp.write_text(json.dumps(loaded, indent=1))
            tmp.replace(record)
    if (seed / "sources.json").exists():
        sources_import(seed / "sources.json")
    # Not skipped when unchanged: a new calendar can need names that were already there.
    translations_import(*sorted((seed / "translations").glob("*.json")))
    translate_load()


# ---------------------------------------------------------------- claims


@claims.command(name="list")
def claims_list(all: bool = False) -> None:
    """Open claims (--all for every status)."""
    with _conn() as conn:
        rows = services.list_claims(conn, None if all else "open")
    for c in rows:
        print(
            f"#{c['id']:<5} {c['status']:<9} {c['kind']:<9} {c['created_at']} "
            f"{c['email']:<30} {c['target_url'][:60]}"
        )
    print(f"({len(rows)} shown)")


@claims.command
def show(claim_id: int) -> None:
    """Everything in one claim."""
    with _conn() as conn:
        c = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
    if not c:
        sys.exit("not found")
    for k, v in c.items():
        if k != "ip_hash":
            print(f"{k:>13}: {v}")


@claims.command
def resolve(claim_id: int, note: str = "", dismiss: bool = False, reopen: bool = False) -> None:
    """Mark a claim resolved (or --dismiss, or --reopen) with an optional note."""
    status = "open" if reopen else "dismissed" if dismiss else "resolved"
    with _conn() as conn:
        ok = services.resolve_claim(conn, claim_id, status, note)
    print(f"#{claim_id} -> {status}" if ok else "not found")


# ---------------------------------------------------------------- translations


def _jobs(langs: str, deck: list[str] | None, fill_names: bool, fields: str = ""):
    from . import translate

    with db.read() as conn:
        return translate.find_jobs(
            conn,
            translate.tier_langs(langs),
            decks=deck or None,
            fill_names=fill_names,
            fields=[f.strip() for f in fields.split(",") if f.strip()] or None,
        )


def _save_jobs(jobs, memory) -> int:
    """Write the jobs the memory now answers, in one short write transaction."""
    from . import translate

    if not jobs:
        return 0
    with _conn() as conn:
        left = translate.apply_memory(conn, jobs, memory)
    return len(jobs) - len(left)


@translate_app.command(name="stats")
def translate_stats(
    langs: str = "tier1",
    deck: list[str] | None = None,
    fill_names: bool = True,
    fields: str = "",
) -> None:
    """How much is left to translate: rows, and unique texts x languages (what a translator
    sees), before and after what seed/translations/machine/ already answers. `--fields name`
    (or description, title, blurb; comma list) narrows it."""
    from . import translate

    jobs = _jobs(langs, deck, fill_names, fields)
    memory = translate.Memory.load()
    left = [j for j in jobs if memory.get(j.lang, j.text) is None]
    for label, js in (("missing in the database", jobs), ("not in the seed memory", left)):
        print(label + ": " + ", ".join(f"{k} {v:,}" for k, v in translate.size(js).items()))
    per_deck: dict[str, int] = {}
    for items in translate.pending_items(left).values():
        for it in items:
            per_deck[it.deck] = per_deck.get(it.deck, 0) + len(it.text)
    for d, n in sorted(per_deck.items(), key=lambda kv: -kv[1]):
        print(f"  {d:40} {n:>10,} chars x languages")


@translate_app.command(name="load")
def translate_load(
    langs: str = "all", deck: list[str] | None = None, fill_names: bool = True
) -> None:
    """Save the seed/translations/machine/ memory into the database as machine rows, wherever a
    field has no approved row and no up-to-date machine row, and rewrite machine rows whose
    translation the memory has since corrected. Safe to re-run."""
    from . import translate

    jobs = _jobs(langs, deck, fill_names)
    memory = translate.Memory.load()
    n = _save_jobs(jobs, memory)
    with _conn() as conn:
        fixed = translate.refresh_machine(conn, memory, translate.tier_langs(langs))
    print(
        f"saved {n:,} machine translations, corrected {fixed:,}; "
        f"{len(jobs) - n:,} still untranslated"
    )


@translate_app.command(name="export")
def translate_export(
    out: Path,
    langs: str = "lt",
    deck: list[str] | None = None,
    fill_names: bool = True,
    fields: str = "",
    chunk: int = 200,
) -> None:
    """Write the texts still to translate into the directory OUT as JSONL chunks, one language
    and one deck per chunk, at most --chunk texts each: `lt-international-001.jsonl`. A row is
    {lang, id, field, deck, country, source, text}; the translator fills `text` (empty)
    following seed/translations/machine/GUIDE.md. Read the files back with `import`."""
    from . import translate

    memory = translate.Memory.load()
    jobs = [j for j in _jobs(langs, deck, fill_names, fields) if memory.get(j.lang, j.text) is None]
    out.mkdir(parents=True, exist_ok=True)
    files = n = 0
    for lang, items in translate.pending_items(jobs).items():
        counts: dict[str, int] = {}
        for batch in translate.batches(items, max_items=chunk):
            name = batch[0].deck
            counts[name] = counts.get(name, 0) + 1
            path = out / f"{lang}-{name}-{counts[name]:03d}.jsonl"
            with path.open("w") as fh:
                for it in batch:
                    row = {"lang": lang, "id": it.hash, "field": it.field, "deck": it.deck,
                           "country": it.scope, "source": it.text, "text": ""}  # fmt: skip
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            files += 1
            n += len(batch)
    print(f"wrote {n:,} texts in {files} files to {out}")


@translate_app.command(name="import")
def translate_import(
    path: Path,
    origin: str = "machine:claude-code",
    langs: str = "all",
    fill_names: bool = True,
) -> None:
    """Read translated JSONL (a file, or a directory of `export` chunks) into
    seed/translations/machine/ and the database. Rows that fail the checks (empty, too long, a
    number or code lost) or whose id isn't pending are listed and skipped."""
    from . import translate

    memory = translate.Memory.load()
    jobs = _jobs(langs, None, fill_names)
    pending = translate.pending_items(jobs)
    index = {(lang, it.hash): it for lang, items in pending.items() for it in items}
    results: dict[str, dict[str, object]] = {}
    unfilled = 0
    files = sorted(path.glob("*.jsonl")) if path.is_dir() else [path]
    for file in files:
        for line in file.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                if r["text"].strip():
                    results.setdefault(r["lang"], {})[r["id"]] = r["text"]
                else:
                    unfilled += 1
    added = skipped = 0
    for lang, got in results.items():
        items = [index[(lang, h)] for h in got if (lang, h) in index]
        skipped += len(got) - len(items)
        n, bad = translate.add_results(memory, items, lang, got, origin)
        added += n
        for it in bad:
            print(f"rejected {lang} {it.hash}: {got.get(it.hash)!r} for {it.text!r}")
    memory.save()
    print(
        f"added {added:,} to the seed memory ({skipped:,} not pending, {unfilled:,} left empty); "
        f"saved {_save_jobs(jobs, memory):,} rows"
    )


# ---------------------------------------------------------------- interface text


@ui_app.command(name="stats")
def ui_stats(langs: str = "tier1") -> None:
    """How many interface strings the templates hold, and how many each language still lacks."""
    from . import ui

    entries, problems = ui.extract()
    print(f"{len(entries)} strings ({sum(len(e.key) for e in entries):,} characters)")
    for p in problems:
        print(f"  problem: {p}")
    for lang in ui.lang_list(langs):
        print(f"  {lang}: {len(ui.missing(lang))} missing")


@ui_app.command(name="check")
def ui_check() -> None:
    """Fail on template calls that can't be extracted, and on catalog entries that are stale
    (English text no longer in a template) or have placeholders that differ from the source."""
    from . import ui

    entries, problems = ui.extract()
    by_key = {e.key: e for e in entries}
    for path in sorted(ui.UI_DIR.glob("*.json")):
        lang = path.stem
        for key, value in ui.catalog(lang).items():
            entry = by_key.get(key)
            if entry is None:
                problems.append(f"{lang}: unused entry {key!r}")
            elif ui.check_entry(entry, value) is None:
                problems.append(f"{lang}: bad placeholders or forms for {key!r}")
    for p in problems:
        print(p)
    if problems:
        raise SystemExit(1)
    print(f"ok: {len(entries)} strings")


@ui_app.command(name="export")
def ui_export(out: Path, langs: str = "lt") -> None:
    """Write the strings a language lacks into the directory OUT, `<lang>.jsonl`: rows
    {lang, id, source, text: ""}; for a plural also `plural` (the English plural) and `forms` (the
    categories to fill), with `text` an empty object. Fill them following
    seed/translations/machine/GUIDE.md ("Interface text") and read them back with `import`."""
    from . import ui

    out.mkdir(parents=True, exist_ok=True)
    for lang in ui.lang_list(langs):
        rows = []
        for e in ui.missing(lang):
            row = {"lang": lang, "id": e.id, "source": e.source, "where": e.where}
            if e.other is not None:
                row |= {"plural": e.other, "forms": ui.plural_forms(lang), "text": {}}
            else:
                row["text"] = ""
            rows.append(row)
        (out / f"{lang}.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        )
        print(f"{lang}: wrote {len(rows)} strings to {out / (lang + '.jsonl')}")


@ui_app.command(name="import")
def ui_import(path: Path, origin: str = "machine:claude-code") -> None:
    """Read filled `export` rows (a file, or a directory of them) into the catalogs. Rows that
    fail the checks (empty, placeholders changed, markup added, too long, a plural form missing)
    or whose id isn't a current string are listed and skipped."""
    from . import ui

    files = sorted(path.glob("*.jsonl")) if path.is_dir() else [path]
    index = {e.id: e for e in ui.extract()[0]}
    got: dict[str, dict] = {}
    skipped = unfilled = 0
    for file in files:
        for line in file.read_text().splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            entry = index.get(r["id"])
            if entry is None:
                skipped += 1
                continue
            if not r["text"]:
                unfilled += 1
                continue
            text = ui.check_entry(entry, r["text"])
            if text is None:
                print(f"rejected {r['lang']} {entry.key!r}: {r['text']!r}")
                continue
            got.setdefault(r["lang"], {})[entry.key] = text
    for lang, strings in got.items():
        ui.save_catalog(lang, {**ui.catalog(lang), **strings}, origin)
        print(f"{lang}: added {len(strings)}; {len(ui.missing(lang))} still missing")
    print(f"{skipped} not current, {unfilled} left empty")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
