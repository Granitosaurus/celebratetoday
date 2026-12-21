# celebratetoday.app

Litestar + sqlite web app (a fork of the sticker.homes skeleton); read `README.md`
(run/config/CLI) and `NOTES.md` (design decisions, gotchas) before changing things.
Before touching the front page, site calendars or content imports read `docs/front-page.md`
(what goes where, what never leads, layout and style rules set by the owner).

Vocabulary: an **event** is one named observance with a key emoji, a **day** is an
`mm-dd` page listing its events, a **calendar** collects events (private, link-only or
listed) and is what a Pebble watch loads as JSON.

- Work inside the flake shell: `nix develop` (Python 3.13 from nix, uv, tailwind, ruff).
- Tests: `uv run pytest -W error::DeprecationWarning`. Lint: `ruff check . && ruff format .`.
- Domain logic goes in `celebratetoday/services.py` (takes a connection first);
  handlers stay thin and are registered via Routers.
- Every emoji goes through `emoji.normalize` (Pebble allow-list); never store raw user emoji.
- Tags come from `services.TAGS` only (`clean_tags`).
- No inline scripts/styles/handlers (CSP is `script-src 'self'`).
- A query param called `scope` collides with Litestar's reserved kwarg: use `country`.
- Never commit `.env`, `cloudflared.env`, `data/`, or the built `celebratetoday/static/app.css`.
