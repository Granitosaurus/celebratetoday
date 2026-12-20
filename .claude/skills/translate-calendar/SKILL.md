---
name: translate-calendar
description: Translate a new or existing celebratetoday calendar (or the site interface) into Lithuanian, Thai or another enabled language with Claude Code subagents, then import, review and ship it. Use when a calendar was added or changed, a language was added, or the user says translate, translations, Lithuanian, Thai.
---

# Translating celebratetoday content

Everything here is already built; this is the runbook. Details: `NOTES.md` ("Interface text"),
`seed/translations/machine/GUIDE.md` (rules the translators follow), `seed/translations/ui/GUIDE.md`.

Languages are `config.LANGUAGES` (en source; lt, th). Adding one is a config line plus a UI
catalog plus content; see the comments there.

## Content (event names, descriptions, calendar titles and blurbs)

1. Make sure the calendar is in your scratch DB: `export CT_DATA_DIR=<scratch>`; `ct import seed/events.json`
   and `ct calendar import seed/calendars/<set>.json` (a new calendar needs its spec in `seed/calendars/`).
2. `ct translate stats --langs lt` shows what is left, per deck (calendar slug), in characters.
3. Export one deck at a time: `ct translate export OUT/<deck> --deck <slug> --langs lt`
   (`--fields name|description|title|blurb` narrows). `--deck` also matches decks that share
   events, so flatten and dedupe by `id` before splitting into chunks of about 170 rows.
4. Fan out one subagent per chunk (a few in parallel). Prompt: read `seed/translations/machine/GUIDE.md`
   (and any language notes from earlier reviews), fill `text` in every row, keep `lang`/`id`, write JSONL back.
   Give each agent the Thai/Lithuanian-specific traps found so far (below).
5. `ct translate import OUT --langs lt` writes `seed/translations/machine/<lang>.json` (memory keyed by
   source hash) and the DB. It lists rows it skipped; fix those and import again.
6. Review before merging: dump a TSV of `source<TAB>text` per deck and read it (grep for the known
   failure patterns). Fix by editing the JSONL and re-importing, never by hand in the JSON.
7. `uv run pytest`, `uv run ruff check .`, commit `seed/translations/machine/*.json`, PR, merge.
8. Production: merging does not load anything. After the release deploys, on stork:
   `ssh stork 'podman exec celebratetoday_app_1 ct translate load'` (idempotent; never overwrites approved rows;
   it also rewrites machine rows whose translation was corrected in the memory),
   and `ct translations import /app/seed/translations/holidays.json` for holiday names.
   The image must contain `seed/translations/` (the Dockerfile copies it).

Name-day calendars: the event *names* are people's first names and need no translation; only the
calendar title/blurb and the short descriptions do. Public-holiday calendars: names are already
local; translate the descriptions. The hash memory means a text shared by many events is
translated once, and an edited English text is retranslated on the next export.

## Interface (templates, flash messages)

`ct ui stats` / `ct ui check` (CI runs the check). New or changed `t("...")` strings:
`ct ui export OUT --langs lt`, fill, `ct ui import OUT`. Guide: `seed/translations/ui/GUIDE.md`.
A new page template must be added to `ui.TRANSLATED_TEMPLATES` once every string in it is wrapped.

## Reviewing Thai

Nobody here reads Thai: have a Thai speaker read a TSV sample before approving. Pebble needs a
watch language pack to draw Thai at all.

## Known failure patterns (grep for them)

Lithuanian: imperative names ("...diena" after a verb command), "Boxing Day" calque, every
description starting "Šventė skirta ..." or a subjectless "Švenčia X", English left in place,
dropped years/codes, "Nacionalinė" kept on US fun days, "vertinimo diena" for "Appreciation Day"
(use "pagerbimo"), "sąmoningumo" for "Awareness" (use "supratimo"), food words ("cream cheese" =
kreminis sūris, not "trynių"), wrong animals (groundhog = švilpikas). Decades ("1860s") aren't
caught by the number check: read them ("XIX a. 7-ajame dešimtmetyje", "septintajame dešimtmetyje").

## Correcting translations already in the memory

`import` only takes pending rows. For a review pass over existing text, have reviewers write
`{hash: corrected text}` and apply it with `translate.Memory.put(lang, source, text, origin)`
after `translate.check()` (that is what the 2026-12-21 review did, origin
`machine:claude-code-review`); check each fix's hash really belongs to its source text, since
reviewers do mis-key rows. Then `ct translate load` pushes the corrections to the database.
