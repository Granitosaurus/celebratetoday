"""Runtime configuration, read from environment variables (and an optional .env file)."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from . import __version__

load_dotenv()

SITE_NAME = "celebratetoday.app"
REPO_URL = "https://github.com/Granitosaurus/celebratetoday.app"
# The Android app. Becomes the F-Droid listing once it is there.
ANDROID_URL = "https://github.com/Granitosaurus/celebratetoday-android"
# Set when the Android app opens its welcome (/android?app=1); pages read it to tell they are
# shown inside the app (Chrome shares its cookies with the app).
ANDROID_APP_COOKIE = "android_welcomed"
# The Pebble watch app in the store (its code: github.com/Granitosaurus/celebratetoday-pebble).
PEBBLE_URL = "https://apps.repebble.com/de8042cf61c9484abf9c1bc3"
# The official account. Linked with rel="me" so Mastodon can verify the site on its profile.
SOCIAL_HANDLE = ""
SOCIAL_URL = ""
# The only scope we ask a user for: read their public profile. The site never
# posts, follows or messages as a logged-in user.
MASTODON_SCOPES = "read:accounts"
# Shown at the top of /terms. Change it whenever the wording of the terms changes.
TERMS_UPDATED = "15 December 2026"

# The languages the site is offered in: its interface (seed/translations/ui/) and the text of
# events and calendars (the `translations` table). Scoped to the markets we actually serve:
# English (the source language of the curated data) and Lithuanian and Thai. code (BCP 47, as
# stored in `translations.lang` and passed as `?lang=`) -> (native name, tier). Tier 0 is the
# source language; tier 1 are the languages translated in batches (`ct ui`, `ct translate`).
#
# Adding a language is this one line plus its catalogs: `ct ui export` / `import` for the
# interface, the content tooling for names and facts, a `lang` entry in the Android app's
# locales_config.xml and the Pebble app's picker, and a check that the watch's fonts can draw it
# (Thai needs a language pack on the watch). Importers and the picker ignore anything not here.
# An earlier version listed 22 languages (the name-day countries, then reach languages): see
# git history for the list.
SOURCE_LANG = "en"
LANGUAGES: dict[str, tuple[str, int]] = {
    "en": ("English", 0),
    "lt": ("Lietuvių", 1),
    "th": ("ไทย", 1),
}


@dataclass(slots=True)
class Settings:
    base_url: str = "http://localhost:8000"
    secret_key: str = "change-me"
    data_dir: Path = field(default_factory=lambda: Path("./data"))
    debug: bool = False
    # Per-client-IP cap on abusable POSTs (login, upload, claims), per minute per path.
    rate_limit: int = 10
    contact_email: str = ""
    # Per user: new events per day, and events kept in all.
    events_per_day: int = 40
    user_max_events: int = 1000
    # Per user: translation proposals per day (admins and trusted tokens are exempt).
    translations_per_day: int = 200
    # Drop directory for the operator's traffic stats (see webstats.py); empty = off.
    stats_dir: str = ""
    version: str = __version__

    @property
    def db_path(self) -> Path:
        return self.data_dir / "celebratetoday.sqlite3"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def session_secret(self) -> bytes:
        # The cookie session backend wants exactly 16/24/32 bytes.
        return hashlib.sha256(self.secret_key.encode()).digest()

    @property
    def host(self) -> str:
        return self.base_url.split("://", 1)[-1].rstrip("/")

    def url(self, path: str = "/") -> str:
        return self.base_url.rstrip("/") + "/" + path.lstrip("/")


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, "") or default)


def _check_secret(base_url: str, secret: str) -> str:
    """A public (https) site must not run on the placeholder or a short secret key."""
    if base_url.startswith("https://") and (secret == "change-me" or len(secret) < 32):
        raise SystemExit(
            "CT_SECRET_KEY must be set to a random string of 32+ characters "
            "when CT_BASE_URL is https (try: openssl rand -hex 32)."
        )
    return secret


def load_settings() -> Settings:
    base_url = os.environ.get("CT_BASE_URL", "http://localhost:8000").rstrip("/")
    return Settings(
        base_url=base_url,
        secret_key=_check_secret(base_url, os.environ.get("CT_SECRET_KEY", "change-me")),
        data_dir=Path(os.environ.get("CT_DATA_DIR", "./data")).expanduser(),
        debug=_truthy(os.environ.get("CT_DEBUG")),
        rate_limit=_int("CT_RATE_LIMIT", 10),
        contact_email=os.environ.get("CT_CONTACT_EMAIL", "").strip(),
        events_per_day=_int("CT_EVENTS_PER_DAY", 40),
        user_max_events=_int("CT_USER_MAX_EVENTS", 1000),
        translations_per_day=_int("CT_TRANSLATIONS_PER_DAY", 200),
        stats_dir=os.environ.get("CT_STATS_DIR", "").strip(),
        version=os.environ.get("CT_VERSION", "").strip() or __version__,
    )


settings = load_settings()
