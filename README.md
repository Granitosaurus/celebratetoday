# celebratetoday.app

Every day is somebody's special day. A shared library of **events** (World Chess Day,
National Ravioli Day...), each with **one key emoji** that a Pebble watch can draw, on a page
per **day** of the year. Build your own **calendars** from it (private, public by link, or
public and listed after an admin approves) and load one as JSON, for example on a watch.

Events can be private (yours) or public (admin-approved library), exactly like stickers on
sticker.homes; calendars work like its homes. Login is Mastodon or Bluesky.

Stack: Python 3.13 · Litestar · SQLite (FTS5) · Jinja · Tailwind v4 (layout utilities) + own CSS · vanilla JS
(no inline scripts) · cyclopts CLI. The skeleton is `~/projects/sticker.homes`.

## Development

```sh
cp .env.example .env          # set CT_SECRET_KEY at least
nix develop                   # python, uv, tailwind, ruff; runs `uv sync`
uv run ct import seed/events.json   # the library, once; then the calendars, see below
dev                           # build CSS, serve http://127.0.0.1:8000 with reload
uv run pytest -W error::DeprecationWarning
ruff check . && ruff format .
uv run ct --help
```

The front page needs the calendars too. Without International Days it shows the whole library.
This fills them in (2-3 minutes) and is safe to run again, e.g. after pulling new seed data:

```sh
uv run ct moving import seed/moving.json
uv run ct curate
for f in seed/calendars/*.json; do uv run ct calendar import "$f"; done
uv run ct wikidata import seed/wikidata/observances.json
uv run ct curate
uv run ct sources import seed/sources.json
uv run ct translations import seed/translations/*.json
uv run ct translate load
```

Mastodon redirects back to `CT_BASE_URL/auth/callback`, so log in through
`http://127.0.0.1:8000` on the same machine. Bluesky works the same way: off https the app
uses atproto's `http://localhost` development client, which redirects to `127.0.0.1`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `CT_BASE_URL` | `http://localhost:8000` | Public URL: OAuth redirect, share links, sitemap |
| `CT_SECRET_KEY` | `change-me` | Signs session + CSRF cookies, keys the claims IP hash. The app refuses to start with the default or under 32 chars when `CT_BASE_URL` is https |
| `CT_TRUSTED_PROXIES` | `127.0.0.1` | Peers whose `X-Forwarded-For` is believed (the tunnel/proxy address). Never `*` |
| `CT_DATA_DIR` | `./data` | `celebratetoday.sqlite3`, `backups/` |
| `CT_DEBUG` | off | Tracebacks in responses |
| `CT_RATE_LIMIT` | `10` | Per-IP POSTs/minute on login, new events, claims; `0` disables |
| `CT_EVENTS_PER_DAY` | `40` | New events per user per day (admins exempt) |
| `CT_USER_MAX_EVENTS` | `1000` | Events per user |
| `CT_TRANSLATIONS_PER_DAY` | `200` | Translation proposals per user per day (admins and trusted tokens exempt) |
| `CT_CONTACT_EMAIL` | empty | Shown on `/claims` as an alternative channel |
| `CT_STATS_DIR` | empty | Drop directory for operator traffic stats (see NOTES.md) |

## Dataset

`seed/events.json` is the library (name, emoji, date, scope, tags, source...). `ct import`
is idempotent (existing name+day are skipped). Cleaning it up with an LLM:

```sh
uv run python scripts/enrich.py --out build/enrich      # tags + emoji, batches of whole days
uv run ct enrich build/enrich/batch-000.json            # dry run: shows every change
uv run ct enrich build/enrich/batch-000.json --apply
uv run python scripts/describe.py --out build/describe   # one-line descriptions
uv run ct describe build/describe/batch-000.json --apply
uv run ct export seed/events.json                       # write the cleaned library back
uv run ct curate                                        # file events into International + countries
```

## Admin CLI

Admins live in the database (`users.is_admin`). Someone has to log in once, then:

```sh
ct admin grant you@fosstodon.org     # or a Bluesky handle; or: revoke
ct admin users / ban user@instance [--unban]
ct events queue / approve <id> / reject <id> --note "why" / hide <id> [--unhide]
ct events list [--status pending] [-q chess] [--tag food] [--untagged]
ct calendar list [--public] / calendar hide <id> [--unhide]   # flags P/H, then L listed, R in review, X declined
ct claims list [--all] / show <id> / resolve <id> [--note ..] [--dismiss|--reopen]
ct stats / backup / serve / init-db / import / export / official / enrich
ct translate load                       # save seed/translations/machine/ as machine rows (re-runnable)
ct translate stats [--langs tier1]      # what is left to translate, per deck
ct translate export todo/ [--langs lt] [--deck official] [--fields name]   # chunks for a translator
ct translate import todo/                # check and store the filled chunks (GUIDE.md in seed/translations/machine/)
ct moving import seed/moving.json       # date the days that move (Easter, Labor Day) for each year
ct ui stats | export todo/ --langs lt | import todo/ | check   # interface text, seed/translations/ui/
```

The review queue, listing requests, claims inbox and takedown buttons are at `/admin` (a 404
for non-admins).

## How it fits together

- **Users** log in with Mastodon (`read:accounts`) or Bluesky / any atproto account
  (authentication only). The token is revoked right after login and never stored.
- **Events**: `private` -> `pending` -> `public` (admin approved) or `rejected`; `hidden` is a
  takedown. Tags come from a fixed vocabulary; the emoji from the Pebble allow-list.
- **Days**: `/07-20`, `/201` (day of year, redirects), `/month/7`, `/today`. Feb 29 is real.
  `/today.json` is today's events in some public calendars, for a phone widget. Signed-in
  users subscribe to calendars and see `/mytoday` (and `/mytoday.json` for a linked phone).
- **Calendars**: private / link only / listed. `/calendar/official`,
  `/user/<acct>/calendar/<slug>`, JSON at `/api/calendars/<id>/export.json`.
- **Translations**: the interface and event and calendar text in English, Lithuanian and Thai
  (`config.LANGUAGES`), under `/lt/...` URLs or `?lang=lt`, otherwise picked from the account,
  the language menu in the header (or the footer), or Accept-Language.
- **Claims** (`/claims`) land in a table for an admin to read; nothing is automated.

See `NOTES.md` for decisions, the export format and follow-ups.

## API and MCP for agents

Scripts and AI agents read the site and propose content with a **personal access token**:
log in, open `/my/tokens` (linked from Mine, `/my`), name a token and copy it (it is shown
once). A token reads what its owner sees logged in, the public library plus their own events
and calendars, but never with admin powers. Each one allows 60 requests a minute; admins can set up to 600
and make **trusted** tokens: what a trusted token proposes is approved on the spot, everyone
else's proposals wait in the same review queues as the site's (`/my/translations` for owners,
`/admin` for the library).

Plain HTTP and JSON:

```sh
curl -H "Authorization: Bearer ctp_..." "https://celebratetoday.app/api/v1/events?q=chess"
```

| Route (`GET` unless noted) | MCP tool | What |
|---|---|---|
| `/api/v1/me` | `whoami` | The token's owner, trust level and rate limit |
| `/api/v1/events?q=&month=&day=&tag=&country=&limit=&offset=` | `search_events` | Search the library plus your own events |
| `/api/v1/events/<id>` | `get_event` | One event with all its fields and its translations |
| `/api/v1/calendars?q=` or `?mine=true` | `list_calendars` | Official + listed calendars, or your own |
| `/api/v1/calendars/<id>/events?month=&missing=&limit=&offset=` | `list_calendar_events` | A calendar's events, in pages; `missing=lt` keeps the ones without an approved Lithuanian name |
| `POST /api/v1/translations` | `propose_translation` | `{"kind": "event", "id": 12, "lang": "lt", "name": "...", "description": "..."}` (calendars: `title`, `blurb`) |
| `POST /api/v1/events` | `propose_event` | A new library event: `name`, `emoji`, `month`, `day`, optional `year`, `country`, `tags`, `description`, `url`, `source_lang` |
| `/api/v1/translations/mine` | `list_my_proposals` | Your proposals and how they were decided |

The same routes are MCP tools at `https://celebratetoday.app/mcp` (Streamable HTTP; the
endpoint needs the token too). In Claude Code:

```sh
claude mcp add --transport http celebratetoday https://celebratetoday.app/mcp \
  --header "Authorization: Bearer ctp_..."
```

Clients that take a JSON config (Claude Code's `.mcp.json`, Cursor and others):

```json
{
  "mcpServers": {
    "celebratetoday": {
      "type": "http",
      "url": "https://celebratetoday.app/mcp",
      "headers": { "Authorization": "Bearer ctp_..." }
    }
  }
}
```

Locally use `http://127.0.0.1:8000/mcp` with a token made on your dev server.

## License

The code is licensed under the [GNU AGPL-3.0](LICENSE.md). The event data comes from public
lists (thereisadayforthat.com, the UN observances list) and user contributions; names and
dates are facts, descriptions are short and link to their sources.
