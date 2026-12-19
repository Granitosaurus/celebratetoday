"""Content languages: the supported list, normalizing a language tag, and picking one per request.

Only event and calendar *content* is translated (names, facts, titles, blurbs); the site's
own UI stays English and browser translation covers it, so there is no gettext here.
The translations themselves live in the `translations` table (see `services`, "translations").
"""

from __future__ import annotations

import re

from litestar import Request

from .config import LANGUAGES, SOURCE_LANG

__all__ = ["LANGUAGES", "SOURCE_LANG", "normalize_lang", "request_lang", "tier"]

_BY_LOWER = {code.lower(): code for code in LANGUAGES}
_TAG_RE = re.compile(r"^[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{1,8})*$")
# Chinese tags that mean Simplified script; Traditional ones (zh-TW, zh-HK, zh-Hant) are
# deliberately not mapped, so they fall back to the source text instead of the wrong script.
_SIMPLIFIED = {"zh", "zh-cn", "zh-sg", "zh-my", "zh-hans"}


def normalize_lang(value: object) -> str | None:
    """A supported language code for `value`, or None.

    Case and `_` vs `-` don't matter. `zh`, `zh-CN`, `zh-Hans-*` mean `zh-Hans`; other
    region or script subtags fall back to the primary language (`pt-BR` -> `pt`,
    `en-GB` -> `en`). Anything unsupported or malformed is None, never an error, because
    clients pass whatever the phone or watch is set to.
    """
    if not isinstance(value, str):
        return None
    tag = value.strip().replace("_", "-")
    if not tag or len(tag) > 35 or not _TAG_RE.match(tag):
        return None
    low = tag.lower()
    if low in _BY_LOWER:
        return _BY_LOWER[low]
    primary = low.split("-", 1)[0]
    if primary == "zh":
        parts = low.split("-")
        if low in _SIMPLIFIED or (len(parts) > 1 and parts[1] == "hans"):
            return "zh-Hans"
        return None
    return _BY_LOWER.get(primary)


def tier(code: str) -> int:
    """0 for the source language, 1 or 2 for the translated ones (see config.LANGUAGES)."""
    return LANGUAGES[code][1]


def request_lang(request: Request) -> str:
    """The content language for this request. Today: `?lang=` if supported, else the source
    language. This is the one place later code extends (account setting, cookie,
    Accept-Language, `/lt/` URLs), so handlers should call it rather than read `lang`."""
    return normalize_lang(request.query_params.get("lang")) or SOURCE_LANG
