# Implementation notes

Why things are the way they are. First iteration: 2026-12-15. This is the rebase of the
2026-09 prototype (`~/projects/pebble-celebrate-today/web`, itself a giveaway.quest copy)
onto the sticker.homes skeleton: same deployment (public GitHub, stork pulls tags), same
login (Mastodon + Bluesky), same moderation model.

## Vocabulary

| Term | Is | sticker.homes equivalent |
|---|---|---|
| **event** | one named observance with a key emoji, date, scope, tags | sticker |
| **day** | an `mm-dd` page (Feb 29 included) listing its events | - |
| **calendar** | a collection of events; what a watch loads as JSON | home |

Use these words in UI, code and docs. ("entry", "dataset", "set" were the prototype's.)

## Decisions taken with the owner

- **New public repo, web only** (2026-12-15). The old monorepo had `web/` and `watchapp/`;
  the watch app stays in `pebble-celebrate-today` and will fetch calendars from this site.
  stork pulls anonymously, so the repo must be public (AGPL-3.0, like sticker.homes).
- **No scrapers in the repo.** The dataset (`seed/events.json`, 2,579 events from
  thereisadayforthat + the UN list) is the source of truth now; `ct import` loads it.
  `ct export` writes it back out after cleanup.
- **LLM cleanup is offline and reviewed**: `scripts/enrich.py` asks `claude -p` for tags +
  emoji in batches of whole days and writes JSON files; `ct enrich` dry-runs them and
  `--apply` writes. See "Tags and emoji".

## Events and visibility

- `events.status`: `private` (owner only) -> `pending` (submitted) -> `public` (admin
  approved) or `rejected`. `hidden` is an admin takedown. Same lifecycle as stickers.
- `owner_id` is NULL for the curated seed. Seed events are `public` from the start.
- **Editing an approved event** as its owner sends it back to `pending` (the library stays
  checked); admins' edits don't.
- **Dedupe key**: (lower(name), month, day, year). Library events collide only with library
  events; a private one only with the same owner's own (`find_duplicate`), so a private
  "Christmas" can sit beside the public one. Approving a duplicate is refused.
- **Moving days** (Labor Day, Easter, Diwali; schema v9, 2026-12-23) are **one event** with a
  date per year in `event_dates` and `events.moves = 1`, so likes, clips, the page and the
  drawing stay with it from year to year. `seed/moving.json` says how each moves: a `rule`
  ("3 mon jan", "easter -47", see `moving.py`) or listed `dates` (lunar, Hebrew and Islamic
  days; Islamic ones follow Umm al-Qura and can be a day off locally). `ct moving import`
  dates them through 2036 (`moving.YEARS`). A few move but aren't known ahead (Equal Pay Day,
  FA Cup Final): they have 2026 only, so add their `dates` when announced; a year without a
  date is one the event isn't shown in.
  - `events.month/day` of a moving event is only its key, the date in `seed/events.json`. Read
    the **`occurrences`** view (one row per event and date) for anything about dates, always
    filtered by year. It is fast by date, slow for a whole calendar: `calendar_events(years=)`.
  - **People's own** events (2026-12-26): the form asks "Same date every year" or "Only on
    certain dates", a date box each, several in one year allowed. One date is a plain `year`
    event, more make it a moving one with rows in `event_dates`. Only the owner's events can be
    re-dated this way: a library event that moves keeps its seed's dates (`dates_locked`).
  - `events.year` alone still means "that year only" (an eclipse, a country's bridge day).
  - A calendar spec's rows may carry `rule`/`dates` too. A country spec's "Easter 2027" finds
    the library's moving Easter (`find_duplicate`), so import moving days before calendars.
- **Several countries** (schema v13, 2026-12-26): `events.scope` is the first (or `WW`) and
  `events.also_in` the rest, so the watch export and the API's `scope` stay one code. Read them
  with `services.countries_of`. `ct curate` files the event in each country's calendar and the
  country filter finds it under each. An import row or the form gives them as one `scope`
  ("LT LV", or a list); naming a country beats Worldwide.
- **Several source links**: `events.url` is the first, `events.links` the rest
  (`services.links_of`). They are the person's, apart from the curated `event_sources`.
- **Public calendars show everything in them**, the owner's unreviewed private events
  included (`can_view_event` encodes this), as with sticker.homes' homes. Cloning skips
  events the cloner can't use, so private events don't spread.
- **Visibility of a calendar** is private / unlisted (public link) / listed. Listing needs
  admin approval (`calendars.listing`: unlisted|pending|listed|rejected). Adding the owner's
  own non-library events to a *listed* calendar sends it back to `pending`. Directories
  (`/calendars`, profiles, sitemap) filter on `services.LISTED_SQL`; new directory queries
  must use it too. Unlisted/private pages send `noindex`.
- **Site calendars by scope** (2026-12-22; before that one "Official" calendar held everything,
  ~60% of it US national days). `ct curate` (`services.fill_site_calendars`) files every
  library event with an emoji by its scope (rules and why: docs/front-page.md). Military,
  royal and political days (`EXCLUDE_FROM_SITE_*`: tags or a coarse name regex) go nowhere
  unless they are a country's public holiday (tag `holiday`); remembrance days are kept:
  - `WW` -> **International Days** (`owner_id NULL`, slug `international`). Only worldwide,
    non-religious events (`EXCLUDE_FROM_INTERNATIONAL_*`: the `faith` tag or a religious name):
    a country-scoped event found in it is moved to its country (emoji override kept), a
    religious one is dropped, so worldwide religious days are in no site calendar.
  - a country code -> that **country's calendar**, religious days included (`calendars.country`, schema v7, unique per
    country among site calendars), titled with Babel's short English name ("United States",
    "Russia"), slug from the title, made listed the first time an event needs it (64 today).
    Its public holidays come from `seed/calendars/holidays-<cc>.json` (`"country": "LT"` in the
    spec), every one tagged `holiday` (also added to reused library events like Christmas Day,
    so the tag means "a day off by law somewhere"). Re-importing a country spec prunes only
    spec events, never the country's library events.
    Australia's spec has the holidays of single states too, tagged `holiday` as well; the
    description says where it is a day off.
  Excluded events stay in the library and on day pages, and anyone can add them to their own
  calendars. `ct curate` also renames the pre-v7 calendars in place (Official -> International
  Days, US Days and "<Country> Public Holidays" -> the country), keeping ids, likes and follows
  and dropping their title/blurb translations; run `ct translate load` after it.
- **US "national days"** have no authority behind them: Congress stopped commemorative laws in
  1995 (Senate resolutions are symbolic), a few dozen are presidential proclamations, the rest
  are self-declared (companies, charities, fans; National Day Calendar registers them for a
  fee). The United States blurb says so.
- **"National" is dropped when shown** (2026-12-26, `services.shown_name`, applied by
  `translate_events`): "National Pizza Day" reads "Pizza Day" on pages, feeds and exports. The
  stored name, slug and edit form keep it, because seeds, translations and drawings match by it.
  Kept for a country's own day ("National Day of Spain") and set phrases ("National Anthem Day").
- **Lead fallback** (`services._front_stories`): on a day International Days has nothing, the
  lead and "Also today" come from the visitor's country calendar (`FRONT_ROW_BY_LANG`), else the
  row's first country; `stories_calendar` names it for the kicker and it is dropped from the
  row. Same for tomorrow's teaser.
- **Front page three-up row** (`services.front_row`): one country calendar at a time, the
  interface language's country first (`FRONT_ROW_BY_LANG`: en US, lt LT, th TH), the rest by
  title, with arrows like the name days (`?row=<slug>` without JS, the pick remembered in
  localStorage `ct-row`). Only the day's own events (top three by likes); a calendar with
  nothing that day is left out of the arrows, and the row disappears when none has anything.
  Hidden sets use `hidden` (not the name days' stacked grid) so their lazy pictures aren't
  fetched until shown. The classifieds show the country calendars as one "Countries" ad.
- **Front page widgets** (2026-12-22): "of the day" cards carry up to `FRONT_FEATURE_MAX`
  events and step through them with ↑/↓ (`data-cycle` in app.js; `?feat=<slug>.<n>` without
  JS). Eight cards, all on show: two rows of four, two columns on narrow screens. Today's stories (the lead) step the same way with ‹/› (`?story=<n>`), and the list under
  them picks one directly (`data-cycle-pick`). The country row pads a short day with `cta_card` invitations; the first links to
  `/events/new?date=mm-dd&country=XX`, which preselects the scope.
- **Calendar tags** (2026-12-29): `services.CALENDAR_TAGS`, read as `shown_tag` from
  `CALENDAR_SELECT`. Country and name-day calendars get theirs from `country` and the slug; the
  rest have `"tag"` in their spec (stored in `calendars.tag` by the import). The rules are in
  `docs/front-page.md`.
- **Name-day country** comes from the calendar's slug, not the first event's scope: a name in
  two countries' sets (Ieva, Adomas) is one event scoped to whichever set added it first.
- Likes replace the prototype's votes. They rank events on day pages.

## Tags and emoji

- Tags are a **fixed vocabulary** (`services.TAGS`, ~40 keys) so browsing stays tidy;
  `clean_tags` drops anything else and caps at 6. Stored space-separated in `events.tags`,
  matched with `' ' || tags || ' ' LIKE '% t %'` and indexed by the FTS table.
- **One key emoji per event**, stored as the character. `emoji.normalize` reduces whatever
  is pasted to one base codepoint and rejects it unless it's in the Pebble firmware's
  allow-list (`emoji_allowlist.json`, 1,393 codepoints since PebbleOS v4.33.0, generated from
  the firmware's `emoji_test.c` by `scripts/gen_emoji.py`). Flags are refused (all render as
  one generic flag). Regenerate when the firmware grows.
- A calendar may **override** an event's emoji (`calendar_events.emoji`), so two calendars
  can disagree and a user can make days unique inside their own set. The export applies it.
- Imported and curated-set events may have no emoji (name days have none on purpose);
  user-created ones must. International Days and the country calendars skip emoji-less events.
- Uniqueness: the firmware has ~1,300 glyphs for ~2,500 events, so global uniqueness is
  impossible. The enrichment prompt makes emoji unique **within a day**, which is what the
  watch shows.

### Printed emoji images (2026-12-20, gazette redesign)

Pages show emoji as images, not with the visitor's emoji font, so they look the same on every
device and fit the newsprint look. `scripts/press_emoji.py` draws every allow-listed codepoint
with Noto Color Emoji and writes `static/emoji/press/<HEX>.webp` (480px halftone in four muted
process inks, placed on the page with `mix-blend-mode: multiply`) and `static/emoji/flat/<HEX>.webp`
(72px plain glyph for small places). Templates call `emoji_img(char, kind, cls, alt)`, which
falls back to the character when no image exists.

- Built in the Dockerfile's `emoji` stage, `press-emoji` in the dev shell (`dev` runs it once).
- **Print cache** (2026-12-24): both print steps rerun on every release, so `--cache` keeps the
  prints in a build cache mount, by a hash of the artwork, the print code and the library
  versions. Unused ones are dropped. On stork it is under /var/tmp/buildah-cache-<uid>; deleting
  it only costs one slow build.
  Output is gitignored: about 64MB and 11 CPU-minutes, cached until the script, allow-list or lock
  change. Python deps are the `press` dependency group, not runtime ones.
- The font is Google's v2.051 release file, pinned by sha256 in both flake.nix and the
  Dockerfile. nixpkgs' own build of the font differs byte for byte, so don't use it. Local
  and Docker output are byte-identical.
- No colour glyph for 2192 → , 25AF ▯ , 25BA ► , 2605 ★ (text-only symbols): they fall back to text.

### Event drawings (2026-12-22)

Many events share an emoji that isn't really them (313 birds are 🐦), so the web pages can show a
drawing of the event instead. The watch, exports and API keep the emoji.

- **Made** by `scripts/draw_events.py` with `claude -p` on a Claude subscription, as SVG: a spec,
  then a drawing. `--verify` adds a check by Claude and a redraw; it is off because it was most of
  the cost and usually too strict. Its docstring has the commands. Working files are in `data/event-art/`, which is not in git.
- **Backfilled** a few at a time, by hand, because drawing uses a lot of credits:
  `draw_events.py --backfill --limit 20` takes the next events without a drawing (soonest day
  first; `--dry-run` lists them) in the calendars its `DRAWN` lists (add a new one there), then `review_art.py`, then `publish_art.py` and a commit.
- **Reviewed** with `scripts/review_art.py`, a local page to mark drawings for redo,
  before publishing.
- **Published** by `scripts/publish_art.py` to `seed/art/<calendar>/<slug>.svg` (committed: a
  drawing can't be made the same way twice) and `celebratetoday/event_art.json`.
- **Printed** from those SVGs by `scripts/press_art.py` into static/art, in the Dockerfile's
  `art` stage and by `publish_art.py` locally. Same two kinds as the emoji. Gitignored.
- **Shown** by `event_img(event, kind)` in templates (`celebratetoday/art.py`), matched by date
  and slug, so there is nothing in the database. Only for site events, and only while the emoji
  the page would show is the one the drawing replaces: a calendar's own emoji wins. No drawing
  or no printed image means the emoji. Calendar cards and the front page's month grid still
  show emoji.
- Visitors only get the printed images, never the SVGs, and tests check those hold nothing active.

Background and the model comparison: `docs/design/emoji-art/README.md`.

## Link previews (2026-12-23)

Every page has Open Graph tags (`base.html.jinja`), and events, days, months and calendars have
a picture of their own; other pages get the site's card.

- **Drawn** at request time by `cards.py` with Pillow (the one runtime image dependency), from the
  site's fonts, paper and printed pictures: about 0.1 s and 160 KB each. Kept in a small
  in-memory cache, then by Cloudflare for an hour (see Caching).
- **`/card/...jpg`** (`routes/cards.py`) shows only what an anonymous visitor may see, in the
  language of its URL (`/lt/card/...`), never the cookie's or Accept-Language's.
- **`?v=`** is a hash of what is on the card, so an edit gives a new URL. The route ignores it.
  Bump `cards.DESIGN` when the drawing itself changes.
- **Latin only**, like the fonts: a card with Thai text shows the untranslated text, and a title
  that can't be drawn at all gets the site's card. The og: text is always translated.
- The front page's preview names no day (sites keep previews for weeks); a `/?date=` link
  previews as that day and has its own `og:url`, or sites would follow the canonical to `/`.
- `og:title` is the page title without the site's name; override the `og_title` block to change it.

## Caching (2026-12-23)

The site is only reachable through the Cloudflare Tunnel, so Cloudflare sits in front of every
request. It caches by file extension (images, css, js, fonts, plus robots.txt; not HTML, JSON or
XML, so the sitemap's header only helps its readers) and never a response that sets a cookie. The CSRF middleware sets one on any first visit, which is why
nothing under `/static` was cached until now.

| What | `Cache-Control` |
|---|---|
| `/static/...?v=<hash>` (images, css, js) | `public, max-age=31536000, immutable` |
| `/static/...` without the current hash (fonts, paper, emoji.json) | `public, max-age=86400` |
| `/card/...jpg`, robots.txt, sitemap.xml | `public, max-age=3600` |
| `/today.json`, public export.json | `max-age=300`, `public` only with the language in the URL |
| pages | `private, no-cache` |
| HTML error pages, `/mytoday.json`, private exports, `/api/v1/*` | `no-store` |

- **`shared_cache_middleware`** (`app.py`, from sticker.homes) drops Set-Cookie from every
  `public` response. So never mark something `public` that depends on who asks.
- **`assets.url`** (`static_url` in templates) adds the hash of the file's content. Link static
  files through it, `emoji_img` or `event_img`, never as a bare path.
- **No purging**, unlike sticker.homes (`cdn.py` there): its images are uploads that can turn
  private, ours are public build output whose URL changes with the content. Cards can show a
  user's event, hence only an hour.
- **Pages can't be cached at the edge**: each holds the visitor's CSRF token, login and language.
- **Calendar pages share their events and day list in memory** (`memo.py`,
  `services.calendar_year`, 2026-12-30): a crawler walking `?story=<n>` over every event, year
  and language made each request read and render up to 3,000 events. Any write through
  `db.connect` drops everything remembered; writes from outside the process (`ct` in the
  container) show within a minute. What it returns is shared between requests: copy an event
  before changing it. Pass `db.writes()` taken *before* `db.read()`, or an old snapshot could be
  kept as new. The owner's own list has forms with their CSRF token and is never kept.
- **Pages render in the handler's thread** (`web._Page`), not on the event loop as Litestar does
  with a `Template`, so a large page doesn't hold up the others.
- **`assets.digest` looks at a file at most every 5 seconds**: a page can show 1,400 images.
- **Cloudflare ignores `Vary`** for Accept-Language and Cookie. A Cache Rule for the JSON would
  be safe only because the answers without a language in the URL are `private`.
- **Browser Cache TTL** in the Cloudflare zone must be "Respect Existing Headers". Its default
  raises a shorter `max-age` to 4 hours in browsers (seen on sticker.homes), so a taken-down
  card would linger there. Check: `/card/site.jpg` should arrive with `max-age=3600`.
- Replacing a font, `paper.webp` or `emoji.json` in place takes up to a day to reach people.

## Export format (`/api/calendars/<id>/export.json`)

```json
{"v": 2, "calendar": "international", "name": "International Days",
 "days": {"07-20": [{"n": "International Chess Day", "e": "♟", "s": "WW"}]}}
```

Short keys because it lands in phone `localStorage`. `y` = year (floating days), `d` =
description (only with `?full=1`). `?year=` picks the year (default: current). The body has
no timestamp so the ETag is stable until the data changes; `If-None-Match` gets a 304.
Anyone who can see the calendar can fetch it; a private one is 404 for others.

## Feeds (`/calendar/<slug>/feed.ics`, `feed.xml`, 2026-12-23)

Next to every public or link-only calendar's page, users' calendars too (`feeds.py`,
`routes/feeds.py`). Private ones are 404: a calendar app has no login (a secret address per
user, which `/mytoday` would need too, is a possible follow-up).

- **iCalendar**: a fixed day is one event repeating yearly from 2024 (a leap year, for Feb 29),
  a moving one is an event per year from last year to two years on. UIDs come from the event id,
  so an edit updates the entry in people's apps instead of adding another.
- **RSS**: one item per day that has events, the last two weeks (UTC), so a calendar of name
  days doesn't flood a reader.
- The language is the URL's only (`/lt/calendar/...`), so they are cacheable (an hour) and
  carry no cookie.

## Today for a widget (`/today.json`)

Feeds a phone home screen widget (Android: Jetpack Glance in a separate app repo; a widget
can't host a WebView, so it draws native rows from this JSON).

```json
{"v": 1, "lang": "en", "date": "2026-12-18", "label": "December 18",
 "url": "https://celebratetoday.app/12-18",
 "calendars": [{"id": 1, "name": "International Days", "emoji": "🌍",
                "url": "https://celebratetoday.app/calendar/international"}],
 "events": [{"id": 42, "name": "International Migrants Day", "emoji": "🧳", "scope": "WW",
             "description": "...", "url": "https://celebratetoday.app/e/...",
             "calendars": [1]}],
 "missing": [7]}
```

- `?calendars=1,5` (comma list, at most 50, order kept); default is International Days,
  not the whole library: the library day now carries every curated set (cities, animals,
  name days...), far too much for a widget.
- `?lang=lt` gives translated names, descriptions and calendar names (see Translations);
  without it the language comes from the account, the cookie or Accept-Language. `lang`
  echoes the language shown.
- `?tz=Asia/Bangkok` picks "today" in that zone; `?date=YYYY-MM-DD` or `MM-DD` (the zone's
  year) overrides it. Without either it is UTC's today. Bad values are a 400 `{"error"}`.
- Readable keys, unlike the watch export (this is not stored in localStorage), and absolute
  links because the widget opens them in the browser or the app.
- An event in several of the calendars is listed once with all their ids and the first
  calendar's emoji override. Order: calendar order, then likes, then name.
- **Anonymous only**: just public (unlisted or listed) calendars, no session, so the answer
  has `max-age=300`, `*` CORS and ETag/304 like the export. It is `public` only with `?lang=`
  (or a `/lt/` prefix), see Caching. A private or deleted calendar goes in `missing` instead of failing the widget.

### `/mytoday` and `/mytoday.json`: the calendars a user subscribed to

- **Subscriptions** (`calendar_subscriptions`, schema v3): a signed-in user subscribes to
  their own calendars or any public (unlisted or listed) one, up to 50, from `/mytoday` or
  the Subscribe button on a calendar page (`POST /mytoday/subscribe|unsubscribe`).
  `can_subscribe_calendar` is stricter than `can_view_calendar`: admins don't get other
  people's private calendars. A calendar that goes private or is taken down drops out of
  the list without deleting the row, so it comes back if that is undone.
- **`/mytoday`** renders today (UTC, nudged to the browser's day by app.js like `/today`)
  from `services.today_payload`, so page and JSON always agree.
- **`/mytoday.json`**: the same payload as `/today.json`, defaulting to the subscriptions
  (`?calendars=` picks any subscribable ones instead; `?tz=`, `?date=` as above). Auth is
  `Authorization: Bearer <token>` from a **watch link** (the device starts it with
  `POST /api/pebble/link`, the owner confirms the code at `/pebble/link`), or the browser's
  login. Unknown token or no login: 401, and the widget falls back to `/today.json`.
  `private, no-store`, CORS `null`, ETag kept for 304s, `touch_watch_link` on use.
- The link pages still say "watch"; reword them to "device" once the Android app links
  through the same flow.

## Translations (schema v5, phase 1 of the i18n roadmap, 2026-12-19)

Only **content** is translated: event names and descriptions, calendar titles and blurbs. The
UI stays English (browser translation covers it), so there is no gettext.

- **Languages** live in one place, `config.LANGUAGES` (code -> native name, tier): English (the
  source), Lithuanian and Thai, the markets actually served. This was 22 languages until
  2026-12-20 (the name-day countries, then reach languages; see git history for the list);
  scoping down keeps every catalog and review small. `i18n.normalize_lang` maps whatever a
  client sends (`LT`, `th-TH`) to a supported code or None, never an error. Everything that
  lists languages reads this dict: the picker (header dropdown and footer), `/lt/` URL
  prefixes, hreflang, the Accept-Language parser, `ct ui` and the content tooling. The
  importers skip rows in other languages (`seed/translations/holidays.json` still holds all
  22, so enabling one needs no regeneration). To add a language: its line in config, a UI
  catalog (`ct ui export`/`import`), content names, the Android `locales_config.xml`, the
  Pebble picker, and a check that the watch fonts can draw it (Thai needs a language pack on
  the watch).
- **`source_lang`** on `events` and `calendars` (default `en`; everything before v5 is English)
  says what language the row's own text is in. The text on the row is never replaced.
- **`translations`** holds one field of one event *or* calendar (CHECK: exactly one of
  `event_id`/`calendar_id`, both cascade) in one language, with a status:
  `machine` (scripts: Wikidata, python-holidays, a model), `proposed` (a person or token,
  never shown), `approved` (owner/admin, or a trusted import), `rejected`. At most one
  machine and one approved row per (target, lang, field), enforced by the partial unique
  indexes that also serve the read path; proposals pile up. `origin`, `author_id`,
  `token_id` (no FK until the token table exists) say who wrote it; `source_hash` is
  `services.source_hash()` of the source text at the time, so a later script can find
  translations of text that has since been edited (they are still shown meanwhile).
- **Write**: `services.save_translation` validates field/lang/status, refuses the row's own
  source language, upserts machine/approved and adds proposals. Permission checks are the
  caller's.
- **Read**: `services.translate_events` / `translate_calendars` swap the fields in place, per
  field approved > machine > source, and set `row["lang"]` to the language shown. One query
  per list (`IN (SELECT value FROM json_each(?))`, so no bound-parameter limit), none when the
  list is already in the asked language. Keep the `status IN ('approved', 'machine')` text
  identical to the index's WHERE or sqlite won't use the partial index.
- **Marking translated text**: the page chrome is English (`<html lang="en">`) until the UI is
  translated, so a translated field carries its own language: `translate_events` /
  `translate_calendars` put `row["translated"] = {field: lang}` and templates print
  `{{ lang_attrs(row, 'name') }}` (`i18n.lang_attrs`) on the element: ` lang="lt"
  translate="no"` for a field we translated (a browser's own translation of the page would
  otherwise garble it), ` lang="<source_lang>"` for source text that isn't English, nothing
  for English. `/mytoday`'s event cards render from the JSON payload, which has no such
  info yet, so they are not marked.
- **Stale sources**: a `machine` row whose `source_hash` no longer matches the current source
  text (the event or calendar was edited) is skipped on read, so the field shows the source
  until it is translated again (`ct translate export` and `import`). An `approved` row stays shown (a person checked it, and
  most edits are typo fixes); the review queue flags it. Check is per field, so an edited name
  doesn't hide a still-valid translated description.
- **Which language** a request gets is `i18n.request_lang(request, user)`, the one resolver
  every route uses: explicit (`?lang=lt`, then a `/lt/` URL prefix) > the account's saved
  language (`users.lang`, schema v6; a linked watch or phone token carries its owner's) >
  the footer picker's `lang` cookie > Accept-Language (q values; English counts like any
  language) > English. Unsupported values are skipped at every step, never an error.
  Used by `/`, `/today`, day pages, `/events`, event pages, calendar pages, `/calendars`,
  profiles, `/mytoday`, `/today.json`, `/mytoday.json` (which always carry `"lang"`) and the
  watch export (`"lang"` only when not English). Edit forms always show the source text.
  Order stays the source order. See "Language selection" below.
- **Trusted imports** (phase 2): `seed/translations/*.json` rows are
  `{name, month, day, year, field, lang, text, origin}`, matched to the public library event
  the same way `ct calendar import` finds it (name + date + year), and saved as `approved`
  by `ct translations import <files>` (`services.import_translations`). Import the calendars
  first. Re-running is safe; an approved translation from another origin family (the part
  of `origin` before `:`, e.g. `web` vs `python-holidays`) is never overwritten.
- `holidays.json` comes from `scripts/holiday_names.py` (python-holidays' localized names,
  matched by date and English name; the aliases and skips in it were checked by hand).
  Tier-2 languages only get names for shared holidays, from each language's home country.
  Left out on purpose: days where a country reuses one name for two days (BG 26 Dec and
  Orthodox Easter Monday, HU 15 Mar and 23 Oct), GR 26 Dec (named for the Synaxis), and
  Greek Orthodox Easter / Holy Saturday / Pentecost, which python-holidays doesn't list.

### Machine translation (`translate.py`, `ct translate`, phase 3)
- **Scope**: the site's own text, i.e. public events with `owner_id IS NULL` and the title/blurb
  of site calendars. User events and calendars are left to their owners (a later
  "Translate this calendar"). A field is queued per language when it has no approved row and
  its machine row is missing or has an old `source_hash`. Only `machine` rows are written, so
  approved and proposed rows are never touched.
- **Names**: name-day names are never translated. City, animal, plant and public-holiday names
  come from Wikidata / python-holidays as approved rows, so their names are skipped
  (`NAMES_FROM_ELSEWHERE`, matched on the calendar slug) unless the event is also in another
  site calendar (e.g. "Dog" is an emoji too). Whatever names those
  imports left missing is machine-translated too (the default since 2026-12-24: no Wikidata label
  import for animals, cities and plants ever landed, so their names stayed English and `stats`
  didn't say so). `--no-fill-names` leaves them out.
- **Translation memory**, `seed/translations/machine/<lang>.json` (apart from the trusted
  imports one folder up): `source_hash -> text`, plus `origin`
  (file default) and `origins` (exceptions); `en.json` holds the sources for reviewers. Keyed by
  source text, so a text on many events (name-day blurbs) is translated once and an edited source
  simply stops matching. Deploy: `ct translate load` (safe to re-run; run it after `ct calendar
  import` of a changed deck, since new hashes only match new rows).
- **Filling the memory** has no API backend: the work is done by Claude Code (or a person).
  `ct translate export todo/ --langs lt --deck international --fields name` writes chunks of 200
  texts, one language and deck each (`lt-international-001.jsonl`, rows `{lang, id, field, deck,
  country, source, text: ""}`); a translator fills `text` following
  `seed/translations/machine/GUIDE.md` (one subagent per chunk works well); `ct translate
  import todo/ --origin machine:claude-code` checks the answers and adds them to the memory and
  the database. Empty rows are skipped, so a run can be stopped and restarted. Official is the
  scope for now (2,255 names = 54k characters per language; its 2,319 descriptions are 259k, so
  names go first with `--fields name`; a field without a translation shows the source).
- **Checks** on every answer (`translate.check`): not empty, within `TRANSLATION_MAX` and at most
  twice the source (+40), and every U+ code and 3-4 digit number (years) of the source still
  there. Other numbers may use local formatting (2,5 mln). Rejected ones stay queued.
- `ct translate stats [--deck international] [--fields name]` gives the size: tier 1 over the whole
  seed data is ~11.6k unique texts (~886k characters), ~139k texts x languages and ~10.6M
  characters; the Official calendar alone is ~4.6k texts.

### Interface text (`ui.py`, `ct ui`, 2026-12-20)

The site's own text (nav, buttons, headings, messages) is translated apart from the content.
Step 2 of the plan, in Lithuanian first, then Thai (2026-12-24).

- **Catalog**: `seed/translations/ui/<lang>.json`, `{"strings": {English text: translation}}`,
  keyed by the English itself. Plurals are `"{n} event || {n} events": {"one":, "few":,
  "many":, "other":}` with the language's CLDR categories (`ui.plural_forms`, via Babel). A
  string with no entry, or whose English was edited (its key then misses), shows in English:
  a stale catalog degrades, never breaks, and there is no hash to keep in step.
- **Templates** call `t("Log in")`, `tn("{n} event", "{n} events", n)`, and `th("... {link}.",
  link=...)` for a sentence around a link built in the template (the sentence is trusted, the
  values are escaped unless already markup). Placeholders are `{name}`. Don't name a loop
  variable `t`. Dates, month and weekday names, numbers and country names come from Babel
  (`date_label`, `month_title`, `month_abbr`, `weekday_heads`, `num`, `country_name`), not the
  catalog: Lithuanian writes "gruodžio 26 d." with the month in the genitive.
- **Which pages**: a page is shown translated only if its template is in
  `ui.TRANSLATED_TEMPLATES` and the language has a catalog (`ui.page_lang`); `render()` sets
  `ui_lang` from that and base.html uses it for `<html lang>`. Add a template to the set when
  all its text, and its macros' text, is wrapped. Until then it is fully English, so
  `<html lang>` never lies. `lang_attrs` marks content relative to the page language.
- **Workflow**: `ct ui stats`, `ct ui export todo/ --langs lt` (the strings still missing, with
  `where` = template:line), a translator fills `text` following `seed/translations/ui/GUIDE.md`,
  `ct ui import todo/`, `ct ui check` (no unextractable `t()` call, no unused or malformed
  catalog entry; run it in CI-like checks). 435 strings, about 11k characters: a language is
  two small passes (the first 179 were the home, day and event pages).
- **Messages from Python** (`InputError`, `flash()`, a form's `error=`) are translated where they
  are shown, not where they are raised, so no language needs to be known in `services.py`:
  `InputError("“{name}” already exists on that day.", name=...)` keeps `str(exc)` as the English
  sentence (the JSON API and logs use it) and carries `.template` and `.params`;
  `flash(request, message, kind, **params)` takes a literal with `{placeholders}`, an
  `InputError`, or a `(one, other)` pair for a plural (count in `n=`) and stores the template
  and params in the session; `render()` looks them up in the page's language
  (`web._shown_message`, `ui.tr`/`ui.trn`). Never build one with an f-string: `ct ui check`
  and the test `test_python_messages_are_extracted` fail on it (the extractor reads
  `InputError(`, `flash(request, ` and `error=` in `ui.PYTHON_SOURCES` with `ast`). The helpers
  take `lang`/`text` positional-only, so any placeholder name works (`{lang}` too).
- **Converted**: every page except admin, about, terms, privacy and the claims form (they stay
  English; machine-translated legal text isn't authoritative). `app.js` gets its two phrases
  from `data-*` attributes (the tag picker). Admin flash messages and the JSON API are English.
- **Typography**: `assets/app.css` gives the big headings (text-4xl and up, line-height 1) more
  room under `:lang(lt)` and `:lang(th)`; Lithuanian ogoneks and Thai tone marks collide with the
  neighbouring lines otherwise. A new language with tall marks needs a line there.
- The interface language of a page is the visitor's language even if the page has no content
  (login, forms): `render()` uses `request_lang` when the handler passes no `content_lang`.

### Clippings and toasts (schema v11, 2026-12-26)

- **Clippings** is everyone's default calendar (`calendars.clippings = 1`, one per owner), where
  the Clip button puts events. `services.set_clip` makes it on the first clip, so there are no
  empty ones: private, followed (clips show on My today), named in the visitor's language. It can
  be renamed and shared like any calendar but not deleted, and isn't held to `MAX_CALENDARS`.
- **Clip**: `POST`/`DELETE /api/events/<id>/clip[?calendar=<id>]` from app.js, the form to `/clip`
  without JavaScript. With only Clippings it is a toggle.
- **Several calendars**: Clip goes to the one last clipped into (`calendars.clipped_at`, set by
  clips only, not by bulk adds or copies; at first Clippings), and ▾ or the toast's "Other
  calendar…" opens a menu with a tick per calendar (`services.clip_choices`, one `#clip-menu` per
  page). "✓ Clipped" and the dashed line mean "in any of my calendars"; pressing it opens the menu
  and never removes by itself, since it may be a calendar built with care. Id 0 (`clip_id`) is
  Clippings, which may not exist yet. Without JavaScript the choice is on the event's page.
- **Logged out**, Clip is a link to `/auth/login?next=...&clip=<event id>`; app.js first explains
  it in a dialog (`#clip-intro`, base.html). The id travels in the login's session entry and
  `_log_in` clips it. Opening that link while logged in changes nothing, as it is a GET.
- **Toasts**: `flash()` messages render in `.toasts` (base.html), fixed at the top, centred. Success and
  info close after 7 seconds, not while hovered or focused; errors and warnings stay. Without
  scripting they sit in the page. Form errors (`error=`) and standing notices stay inline.
- **Add events** on one's own calendar page (`#add-events`, `?add=1&find=&tag=&p=`): a small
  /events in place. `GET /calendars/<id>/find` is its list alone (`_find_events.html.jinja`), which
  app.js fetches while one types; adding uses the clip API with `calendar=<id>`, so this calendar
  is then where Clip goes. An empty calendar opens it by itself. The days below are fetched again
  after each change, the carousel only on the next visit. Each of those lines has a ✕ for the
  owner (`data-remove-event`, `/clip` with `on=0`); Undo adds the event back, without the emoji it
  may have had of its own in this calendar.
- **/calendars** has tabs like /events: Public (listed) and Mine (`?tab=mine`: everything the
  viewer made, Clippings first, and the new-calendar form, both moved from /my). A visitor's Mine
  says what clippings are for.

### Language selection (phase 1b, 2026-12-19)

- **`/lt/...` URLs**: `i18n.install_url_prefix` wraps the app's top-level ASGI handler (not
  `middleware=[...]`, which Litestar runs after routing) and strips a supported code off the
  path before routing, remembering it as `i18n.url_lang(request)`. So every route works under
  every prefix with no duplicated handlers; `/en/...` is explicit English. Codes are matched
  case-insensitively (`/zh-hans/` works, canonical says `/zh-Hans/`).
- **Canonical and hreflang** (`web._language_context`, only for pages whose handler passes
  `content_lang`): canonical is the page's URL under its language's prefix (English: none).
  hreflang lists `en` and `x-default` (the plain URL) plus every language with at least one
  shown translation (`services.translated_langs`, cached 5 minutes). A language with none
  yet would be the English page again, so its prefixed URLs are `noindex` and left out of
  hreflang until the batch fills it. The check is per site, not per page.
- **Plain URLs** follow account / cookie / Accept-Language, so they send
  `Vary: Accept-Language, Cookie` (pages, `/today.json`, the watch export) unless the URL
  itself names the language. Crawlers send no cookie and usually no Accept-Language, so they
  see English on plain URLs and find the rest through hreflang.
- **Footer picker** (`POST /lang`, CSRF-protected): Automatic or one language. Saves to
  `users.lang` when logged in and to the `lang` cookie (1 year) either way, then redirects to
  the same page under the new prefix (English and Automatic: the plain URL). Automatic clears
  both. JS submits on change; the Save button is the no-JS path.
- Internal links stay unprefixed: after a `/lt/` landing, the next page goes by account /
  cookie / Accept-Language. Prefixing every template link is a possible follow-up.
- Clients: the Android widget sends `?lang=` (phone or per-app locale) to `/today.json` and
  `Accept-Language` to `/mytoday.json`, so a linked phone still prefers the account's
  language; the Pebble app sends the watch language as `Accept-Language` and its settings
  override as `?lang=`.



- Same CSP as giveaway.quest (`script-src 'self'`, no inline anything) plus
  `blob:` in img-src for local upload previews. Everything interactive is in
  `static/app.js` (data-attributes) and `static/editor.js`.
- Only cloudhiker.net (random-site explorer) may frame the site, through
  `frame-ancestors`. There is no `X-Frame-Options`, since any value blocks Cloudhiker.
- Litestar gotchas hit here: a query param named `scope` collides with the
  reserved ASGI `scope` kwarg (the library uses `?tab=mine`). Path params need
  `FromPath[...]` and JSON bodies `Annotated[..., Body()]`, or Litestar emits a
  deprecation warning (the tests run with `-W error::DeprecationWarning`).
  `TestClient.set_session_data({})` *merges*, so it doesn't log out; tests use
  `logout()` (sets `user_id` to None).
- `request_max_body_size` is 1 MB, raised to (max_upload_mb × 20 files + 1) MB
  on the two upload routes only.
- Database: `db.connect()` holds the single write lock for its whole block, so
  no network, image decoding or rendering inside it; read-only work uses
  `db.read()`.
- Requests to other servers go through `outbound.request` (total deadline, byte
  cap, no compression), never bare `httpx`.
- A built PDF keeps its images, so visitors only get it while every one is still
  in the home and usable (`services.export_is_shareable`).
- Admin routes 404 for non-admins (guard), so the area isn't advertised.


### Proposals and review (phase 4, 2026-12-19)

- **Anyone signed in proposes** a translation of what they can see (`can_view_event` /
  `can_view_calendar`): `/translate/<event|calendar>/<id>?lang=`. The form starts from the
  shown text (approved, else machine) and only the fields the person changed are sent.
  A proposal is a `proposed` row on the **original** event or calendar.
- **Who reviews** (`services.translation_reviewer`): admins for site-owned events and
  calendars and for every library event (status public, whoever submitted it, for the same
  reason an owner's edit of a library event goes back to review); the owner for the rest.
  Owners review on `/my/translations`, admins on `/admin/translations`; both post to
  `/translations/review` (approve/decline, bulk or one, with an optional corrected text).
- **Approved at once** (`services.auto_approves_translation`, the one hook): when the
  proposer could review it (an owner translating their own non-library event or calendar,
  an admin) or the viewer is a token with `trust == "trusted"` (PR #16: only an admin's
  own token). Tokens never act as admins (`is_admin` 0); `token_id` is stored on the row.
- **Approving promotes the proposal row** to `approved` and deletes the previous approved
  row for that (target, lang, field), so author/token/origin stay on the shown text.
  Declined rows stay as `rejected`, and the same text can't be proposed again (nor an
  approved or waiting one).
- **Limits**: `CT_TRANSLATIONS_PER_DAY` (200) per author per UTC day and
  `MAX_OPEN_PROPOSALS` (500) waiting per author; admins, trusted tokens and auto-approved
  owners are exempt. The POST is also behind the per-IP `write_rate_limit`. Proposals by
  banned authors drop out of the queues.
- The queue flags a proposal whose source text changed after it was written
  (`source_hash`), and shows the text shown now.
- **Curated calendars already reference events**: `calendar_events` is a join table,
  `clone_calendar` copies references, and `import_calendar_spec` reuses any matching
  library event (a user's approved one included), so a translation shows everywhere the
  event is used. The one gap: renaming an event in a set spec creates a new event (the
  dedupe key is the name), and the old one's translations go with it.

## Bluesky login (atproto OAuth, `bluesky.py`)

- Public client, scope `atproto` only. The profile is read without the token from
  Bluesky's public API, so we never need more. A confidential client would only
  buy long sessions, which we don't keep.
- No library: the Python atproto OAuth packages were at 0.1.0. PAR, PKCE and DPoP
  are a few functions on `cryptography`. `dnspython` is for handle TXT records.
- The client id is `<base_url>/oauth/client-metadata.json`, fetched by the user's
  server. Cloudflare must not challenge that path.
- `users.instance` is `atproto` and `remote_id` the DID, so a handle change or a
  server move keeps the account. The handle is refreshed at each login only.
- Handle -> DID -> DID document is checked both ways before redirecting, and the
  token's `sub` must be that DID. Every request is pinned to a checked public IP
  (`outbound.public_request`).
- No account linking: Mastodon and Bluesky logins are separate users.


## Operator traffic stats

- `webstats.py` (same module as giveaway.quest): an ASGI wrapper around `app.asgi_handler`
  (app-level `middleware=` is per matched route and would miss 404s) counts requests per minute,
  per route template, per client IP (hourly) and distinct IPs per day, then writes `stats.json`
  every 15 s to `CT_STATS_DIR` (compose bind-mounts `/var/lib/roost-drop/celebratetoday.app`). The
  host's roost-agent republishes it; roost keeps per-IP rows 14 days. User-Agent is only classed.
- `/static/` and `/card/` hits served from Cloudflare's edge never reach the app, so they aren't
  counted.
- On stork, once: `mkdir /var/lib/roost-drop/celebratetoday.app && podman unshare chown 10001:10001
  /var/lib/roost-drop/celebratetoday.app` (check the container uid in the Dockerfile first).

## The gazette look (2026-12-20)

The site is a friendly newspaper on newsprint: one muted light look (no dark theme, no toggle),
Fraunces for display, Newsreader for text, Libre Franklin for labels, ink black plus one spot
blue and a yellow highlighter. Design study: `docs/design/gazette-prototype.html` (open it in a
browser). Owner decisions: the sparkle mark, emoji printed as "newsprint colour" halftones
(section above), the motto "Something worth celebrating, every day of the year", no pointer
lighting effect.

- **CSS** (`assets/app.css`): daisyUI is gone. Our own components keep daisyUI's class names
  (`btn`, `badge`, `input`, `menu`, `dropdown`, `tabs`, ...) so pages not yet redrawn still work;
  Tailwind stays only for layout utilities. Newspaper pieces: `.story` (a front-page entry;
  `.clipped` when it is in one of the viewer's calendars: the dashed cut line stays),
  `.headline` + `.hl` (headline links get a highlighter sweep), `.photo` (a press photo),
  `.box`, `.ad` (classified ad; calendar cards), `.xword` (the month as a crossword), `.lbl`
  (labels), `.more` ("→" links). Clicking conventions: headline = the event's page, a kicker
  naming a calendar = that calendar, blue "→" = go elsewhere, "✂ Clip" = into my calendar.
- **Fonts** are self-hosted (`static/fonts/`, latin + latin-ext, OFL) because the CSP allows
  only 'self'. Thai falls back to the system's Noto Thai. The paper is a baked tile
  (`static/paper.webp`, `scripts/paper_texture.py`), not a live shader.
- **Front page** (`services.front_page`): stories are International Days' events that day
  (the whole library when there is none), the lead is the first with a
  description. Each other section is a named site calendar, themed, never picked dynamically:
  `FRONT_FEATURES` ("Of the day"), `FRONT_SKY` (sky box, plus the moon from `dates.moon`),
  `FRONT_NAME_DAYS` by interface language. A missing calendar leaves its section out.
- **Selecting on /events** (2026-12-29): a click anywhere on a card, or a mouse drag (a box, worked
  out from pointer events in app.js, scrolling at the window's edges). A drag within one card
  still marks text; touch only taps. The checkboxes stay, out of sight, for the form, the keyboard
  and screen readers, and show when there is no JavaScript.
- **Carousel on /events, /my and calendar pages** (2026-12-23): the front page's `.lead-cycle` over the events listed below
  it (a day's, or the current page of "All"), in the same order; hidden when there are fewer than
  two. `?story=<n>` picks one without JavaScript. Pictures are lazy, so hidden stories cost only
  HTML. Its stories have no `id` (`anchor=false`): the cards own `#event-<id>`.
  Calendar pages have it too (macro `browse_cycle`), starting from today. Those run to thousands
  of events, so the page carries a window (`BROWSE_EACH_WAY`) and the arrows load `?story=<n>`
  past its ends.
- **Redrawn**: front page, day (`services.group_day`: stories, then a section per calendar,
  name days by country), event (article + side column), calendar (listings), month (wall
  calendar, `services.month_stories`). **Not yet**: /events, /calendars, the forms, the "my"
  pages, login/about/admin: new components, old layouts.

## Follow-ups

- Pebble watch app: read `/api/calendars/<id>/export.json`, show emoji from the system font
  (see PLAN.md in `~/projects/pebble-celebrate-today`). A `/pebble/config` page is not built.
- Deploy: stork units, compose, `PROJECTS.md` in /etc/nixos (the old celebratetoday units there
  are dormant; reuse the sticker.homes recipe).
- Edit suggestions on public events (v1: owner/admin edit, everyone else submits their own).

## Access tokens and MCP (`routes/agent.py`, `mcp.py`)

Personal access tokens (`access_tokens`, hash only, `ctp_` prefix so they can't be mixed up
with watch tokens) authenticate `/api/v1/*` and `/mcp`. A token's viewer is never an admin;
`trust` is `trusted` only for an admin's token and only while they stay admin: its proposals
are approved on the spot (`auto_approves_translation`; `token_actor` makes a trusted
token's new event act as the admin), every other token's land in the normal review queues. The rate limit is per token per minute, in memory (`TokenRateLimiter`;
fine because `ct serve` is always one worker). `last_used_at` is written at most every 5
minutes so reads don't take the write lock each time.

litestar-mcp (pinned, pre-1.0) turns the routes marked `mcp_tool=` into tools and runs each
call through Litestar's pipeline: route guards run, route middleware does not. So
`require_token` is both the `/api/v1` router guard and the `/mcp` endpoint guard; it stores the
viewer in `scope["state"]`, which the tool dispatch inherits, so a tool call counts once.
Quirks of 0.23: tools register twice per Router (log quieted in `mcp.py`); its CLI import
fires a Click DeprecationWarning (silenced at import); `sync_to_thread` hides the docstring,
so the `tool()` helper passes it as the route `description`. `/api/v1` and `/mcp` answer JSON
errors (`json_error`), not the login redirect, and are excluded from CSRF (bearer only, and
litestar-mcp rejects cross-origin `Origin` headers on `/mcp`).

Propose tools are `POST` routes with `mcp_tool=` and a dataclass body, which litestar-mcp
exposes as one `data` object argument. `propose_translation` calls the same
`services.propose_translation` as the web form (rows tagged `token_id`, `origin='api'`, the
same daily and open-proposal limits); `propose_event` creates the owner's event and submits
it to the library. Not built yet: fact fixes to existing events, which need an edit-suggestion
queue (see Follow-ups).

## Pebble watch linking

The watchapp's settings page is bundled in the watchapp (`celebratetoday-pebble`), not served
from here: the phone's settings window may only visit declared domains, so it cannot log in
with Mastodon/Bluesky. Public calendars are picked from `GET /api/pebble/calendars`.
For private ones the page calls `POST /api/pebble/link` (a code + secret token, inert), opens
`/pebble/link?code=...` in the real browser, where the owner logs in and confirms; the page
polls `GET /api/pebble/link/<code>`. The phone then sends `Authorization: Bearer <token>` to
the export endpoint (`watch_links` table, hash only). A token reads only its owner's
calendars (never admin powers) and is revoked on `/my/watches`. The `/api/pebble/*` routes
answer `access-control-allow-origin: *` (the page's origin is `null`) and are excluded from
CSRF; abuse is limited by the rate limit and the 15 minute code expiry.

### Wikidata observances (`ct wikidata import`, schema v8, 2026-12-22)

`scripts/wikidata_observances.py` pulls every Wikidata item with a fixed day in the year (P837)
that is a holiday, observance, world day, awareness day or public holiday (3,702 items; SPARQL
lists them, `wbgetentities` fills them in, CC0). Steps: `fetch` writes `seed/wikidata/raw.json`;
`chunks` splits it for reviewers (subagents following `seed/wikidata/GUIDE.md`, which defers to
docs/front-page.md); `check` validates and `merge` collects their answers in
`seed/wikidata/decisions.jsonl`; `review-data` builds the owner's review page (unclear rows,
kept military/political holidays, keep/drop samples) and `apply-review` takes the owner's calls
(`owner: true`, never asked again); `build` writes `seed/wikidata/observances.json` and
`seed/translations/wikidata.json` (LT/TH labels as machine rows).
First pass: 1,420 kept (208 worldwide, the rest in 228 country calendars, 746 public
holidays), 596 duplicates of library events, the rest dropped (religious 983, plus military,
political, defunct, movable, ancient and duds).

`ct wikidata import <file>` (`services.import_wikidata`, idempotent): an item is matched by
`events.wikidata`, else by name and day (then linked, not duplicated); new events are public
library events with `source = "wikidata"`, filed by `ct curate` like any other. `duplicates`
only give their library event the item's popularity. `events.popularity` is the sitelink count
(how many Wikipedias cover it) and only rises; ordering everywhere is likes, then popularity,
then name. Then `ct translations import seed/translations/wikidata.json`.
Re-running `fetch` + `chunks` reviews only new items (decisions are kept by QID).
Gaps: Kosovo (XK) isn't in `countries.json`, so its holidays were dropped; a country holiday
that duplicates a worldwide library event (Emancipation Day, May 1) isn't in that country's
calendar.

### Sources (`ct sources import`, schema v12, 2026-12-26)

An event page lists **Sources** in the side column: the rows of `event_sources`, then the event's
own `url` unless it is one of them. `seed/sources.json` is the truth for the curated ones (an
event that isn't in it loses its rows), found by name and date like translations; `calendars`
gives one list to everything in a site calendar (name days). To add or fix one, edit the file;
every deploy loads it (`ct load-seeds`).
It was filled from Wikidata sitelinks and official websites (only those that answered; un.org
blocks scripts, so its links weren't checked), and by matching names to Wikipedia articles, with
the library's matches read through and corrected by hand. A food or fun day without an article of
its own links to its subject ("National Ravioli Day" to Ravioli). About 150 invented days
("National Goof Off Day") have no source rather than a far-fetched one.
`events.source` is only which import a row came from (code depends on it) and is never shown.

## Curated sets (Astronomy, Moon)

**Deploys load them** (2026-12-24): after a restart `tasks.py` runs `ct load-seeds`, which imports
the specs in `seed/calendars/` that changed since the last time (hashes in
`data/loaded-seeds.json`), then `seed/sources.json`, `seed/translations/*.json` and `ct translate load`. Not included:
`ct import`, `ct moving import`, `ct wikidata import` and `ct curate`; run those by hand.

A curated set is a listed calendar owned by the site, loaded from `seed/calendars/<name>.json`
with `ct calendar import <file>` (idempotent). Events that already exist in the library are
reused; new ones are public library events with `source = "set"`, which keeps them **out of
International Days and the country calendars** (`fill_site_calendars` skips that source; they
still show on day pages). A spec with `"international": true` (Astronomy) uses source
`set-official` instead, so its events are filed by scope like the library's and survive
`ct curate --rebuild`.
**One calendar holds every year** (2026-12-23; there used to be an Astronomy 2027 beside
Astronomy): the calendar page shows one year (`?y=2027`, arrows when it has dated events), the
export this year and next. `"was": ["astronomy-2027"]` in a spec merges the old calendar in, or
renames it, moving followers and likes; `calendar_aliases` keeps its URL (301) and its id (a watch
that follows it) working.
`astronomy.json` has hand-written rows (showers, discoveries, birthdays), and one year's
eclipses, oppositions and elongations per run of `scripts/astronomy.py <year>` (skyfield; only
the solar eclipses are typed in, in the script). `moon.json` is filled the same way by
`scripts/moon.py <year>`. Times are UTC, so an event near midnight can land on the neighbouring
local day. To add a year, run both scripts and `ct calendar import` the files.
The themed daily calendars are called just Animals, Fruit, Cities, Emoji, Mushrooms (since
2026-12-28; "of the day" is in the blurb). `was` keeps the old addresses working.
`fruit-and-vegetables.json` (Fruit) is hand-curated: one fruit per day in the botanical sense, so
tomatoes, squashes, chillies, pods and nuts count but leaves, roots and shoots don't. Dates are
picked at random (not seasonal), each fact taken from and linked to its English Wikipedia article.
Keep it one entry per day when editing. The file keeps its old name because its drawings do.
`mushrooms.json` (Mushrooms) is made by `scripts/mushrooms.py` from `seed/mushrooms.jsonl`:
366 species with a visible fruit body (no truffles, lichens or moulds), picked from iNaturalist by
how often they are seen and then by hand. The common name is the title and the description starts
with the Latin one. Facts come from Wikipedia and never say what is good to eat. All share 🍄, so
they depend on drawings: `scripts/reference_photos.py` downloads CC0 and CC BY photos from
iNaturalist and `draw_events.py --photos` draws with them (about 20% dearer, better shapes).

`flowers.json` (two a day), `dishes.json` (three) and `minerals.json` (one) are made by
`scripts/daily_sets.py` from `seed/flowers.jsonl`, `seed/dishes.jsonl` and `seed/minerals.jsonl`;
edit those, not the calendars. Lines without `pick` are spares. The script keeps an entry off a
date where the library or another calendar already has it, and `PINNED` holds the few that belong to
a day (haggis on Burns Night). Every fact comes from the linked Wikipedia article. Mushrooms and
Flowers are on the front page (2026-12-29); Dishes and Minerals wait for the owner.

### Set roadmap (agreed 2026-12-16)

Next, in the order we plan to build them:
1. **Moon**: new and full moons with traditional names and supermoons (`scripts/moon.py`, done).
2. **Public holidays by country**: one calendar per country using the event `scope` (needs a
   source with a permissive licence, e.g. the Nager.Date API; check each country's coverage).
3. **Positive History**: per day the top 3 uplifting events (not wars or atrocities). Rank by
   Wikidata sitelink count (CC0), filter for the positive ones, Claude writes name and one-liner
   (the year goes in the name: `year` only means "this year only" here). A person reviews it.
4. **Dish of the Day**: one cosmopolitan, non-seasonal food per day, tradition first (July 4
   hot dog), Claude-proposed, human-reviewed; the library already has 707 food-ish events.

Parked until fleshed out: famous birthdays by field (scientists, authors, composers: Wikidata),
space history (launches and landings), a nature calendar (migrations, blooms, harvest; needs
hemisphere handling).
