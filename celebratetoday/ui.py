"""The site's own interface text (buttons, headings, messages) in other languages.

Event and calendar *content* is translated through the `translations` table (see `services`,
"translations"). This is the other half: the fixed text in the templates. It is small and
changes with the code, so it lives in the repo as one catalog per language,
`seed/translations/ui/<lang>.json`, keyed by the English text itself:

    {"lang": "lt", "origin": "machine:claude-code",
     "strings": {"Log in": "Prisijungti",
                 "{n} event || {n} events": {"one": "...", "few": "...", "other": "..."}}}

Templates call `t("Log in")` or `tn("{n} event", "{n} events", n)`. A string with no entry (a new
one, or one whose English was edited, which makes its key miss) is shown in English, so a stale
catalog degrades instead of breaking. Placeholders are `{name}`; a translation must keep exactly
the source's placeholders (`check`). Plural forms are the CLDR categories of the language
(`plural_forms`), via Babel, which also supplies month, weekday and country names.

A page is shown in a language only when its template is listed in `TRANSLATED_TEMPLATES` and the
language has a catalog (`page_lang`): until every string on a page is wrapped, claiming
`<html lang="lt">` for it would be false.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from babel import Locale
from jinja2 import Environment, nodes, pass_context
from markupsafe import Markup

from .config import LANGUAGES, SOURCE_LANG

UI_DIR = Path(__file__).resolve().parent.parent / "seed" / "translations" / "ui"
PLURAL_SEP = " || "
PLACEHOLDER = re.compile(r"\{(\w+)\}")
CATEGORY_ORDER = ("zero", "one", "two", "few", "many", "other")

# Templates whose text is wrapped in t()/tn() (and its macros' text): only these are shown in a
# translated interface. Grow this as pages are converted.
TRANSLATED_TEMPLATES = frozenset(
    {"index.html.jinja", "day.html.jinja", "today.html.jinja", "event.html.jinja"}
)


def locale(lang: str) -> Locale:
    return Locale.parse(lang, sep="-")


def plural_forms(lang: str) -> list[str]:
    """The CLDR plural categories `lang` uses, in order; always ends with `other`.
    English: one, other. Lithuanian: one, few, many, other. Chinese: other."""
    tags = set(locale(lang).plural_form.tags) | {"other"}
    return [c for c in CATEGORY_ORDER if c in tags]


def lang_list(spec: str) -> list[str]:
    """`tier1`, `tier2`, `all` or a comma list of codes -> language codes, in config order."""
    out: list[str] = []
    for part in (p.strip() for p in spec.split(",") if p.strip()):
        if part in ("tier1", "tier2", "all"):
            want = {"tier1": (1,), "tier2": (2,), "all": (1, 2)}[part]
            out += [c for c, (_, tier) in LANGUAGES.items() if tier in want]
        elif part in LANGUAGES and part != SOURCE_LANG:
            out.append(part)
        else:
            raise ValueError(f"unknown language {part!r}")
    return list(dict.fromkeys(out))


def plural_key(one: str, other: str) -> str:
    return f"{one}{PLURAL_SEP}{other}"


@cache
def catalog(lang: str) -> dict[str, str | dict[str, str]]:
    path = UI_DIR / f"{lang}.json"
    if lang == SOURCE_LANG or not path.exists():
        return {}
    return json.loads(path.read_text())["strings"]


def load_cache_clear() -> None:
    """For tests, which point UI_DIR somewhere else."""
    catalog.cache_clear()


def page_lang(lang: str, template: str = "") -> str:
    """The language a page's interface is shown in: `lang` when it has a catalog and the page's
    template is converted, else English. `template` empty means 'a converted page'."""
    if lang == SOURCE_LANG or not catalog(lang):
        return SOURCE_LANG
    if template and template not in TRANSLATED_TEMPLATES:
        return SOURCE_LANG
    return lang


def _format(text: str, source: str, values: dict) -> str:
    try:
        return text.format(**values)
    except (KeyError, IndexError, ValueError):
        return source.format(**values)  # a bad catalog entry never breaks a page


def tr(lang: str, text: str, **values) -> str:
    """`text` in `lang`, or the English `text` itself. `{name}` placeholders take `values`."""
    found = catalog(lang).get(text)
    return _format(found if isinstance(found, str) else text, text, values)


def trn(lang: str, one: str, other: str, n: int, **values) -> str:
    """The plural form of a phrase for the count `n` (also available as `{n}`)."""
    values = {"n": n, **values}
    found = catalog(lang).get(plural_key(one, other))
    if isinstance(found, dict):
        form = locale(lang).plural_form(n)
        text = found.get(form) or found.get("other")
        if text:
            return _format(text, other, values)
    english = one if n == 1 else other
    return english.format(**values)


def check(source: str, text: object, *, other: str | None = None) -> str | None:
    """The cleaned translation, or None when it can't be used: empty, not text, placeholders
    that differ from the source's, markup the source doesn't have, or far longer than the source."""
    if not isinstance(text, str):
        return None
    out = " ".join(text.split())
    want = set(PLACEHOLDER.findall(source if other is None else f"{source} {other}"))
    got = set(PLACEHOLDER.findall(out))
    # a plural form may leave out the count itself ("one" in many languages: "a calendar")
    if not out or got != want and not (other is not None and want - {"n"} <= got <= want):
        return None
    if ("<" in out or ">" in out) and not ("<" in source or ">" in source):
        return None
    if len(out) > max(len(source) * 3, len(source) + 40):
        return None
    return out


# ------------------------------------------------------------------ extraction and catalogs

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
CALLS = {"t": 1, "th": 1, "tn": 2}  # template function -> how many literal strings it takes


@dataclass(frozen=True, slots=True)
class Entry:
    """One string of the interface: `source` (and `other`, the plural form, for `tn`)."""

    source: str
    other: str | None = None
    where: str = ""

    @property
    def key(self) -> str:
        return self.source if self.other is None else plural_key(self.source, self.other)

    @property
    def id(self) -> str:
        return hashlib.sha256(self.key.encode()).hexdigest()[:16]


def extract() -> tuple[list[Entry], list[str]]:
    """Every string the templates pass to t()/th()/tn() (read from the parsed templates, so
    quoting style doesn't matter), plus the tag names and descriptions that `tag_name` looks up.
    Second value: problems, e.g. a call whose text isn't a literal and so can't be extracted."""
    from . import services

    env = Environment()
    found: dict[str, Entry] = {}
    problems: list[str] = []
    for path in sorted(TEMPLATES_DIR.glob("*.jinja")):
        tree = env.parse(path.read_text())
        for call in tree.find_all(nodes.Call):
            name = getattr(call.node, "name", None)
            if not isinstance(call.node, nodes.Name) or name not in CALLS:
                continue
            want = CALLS[name]
            lits = [a.value for a in call.args[:want] if isinstance(a, nodes.Const)]
            where = f"{path.name}:{call.lineno}"
            if len(lits) != want or not all(isinstance(x, str) for x in lits):
                problems.append(f"{where}: {name}() needs literal text, not an expression")
                continue
            entry = Entry(lits[0], lits[1] if want == 2 else None, where)
            found.setdefault(entry.key, entry)
    for slug, description in services.TAGS.items():
        for text in (slug, description):
            found.setdefault(text, Entry(text, where="services.TAGS"))
    return sorted(found.values(), key=lambda e: e.key.lower()), problems


def save_catalog(lang: str, strings: dict[str, str | dict[str, str]], origin: str) -> None:
    """Write `lang`'s catalog (keys sorted, so a diff shows only what changed)."""
    UI_DIR.mkdir(parents=True, exist_ok=True)
    body = {"lang": lang, "origin": origin, "strings": dict(sorted(strings.items()))}
    (UI_DIR / f"{lang}.json").write_text(json.dumps(body, ensure_ascii=False, indent=1) + "\n")
    catalog.cache_clear()


def is_done(lang: str, entry: Entry) -> bool:
    """Whether the catalog answers `entry` completely (every plural form present)."""
    found = catalog(lang).get(entry.key)
    if entry.other is None:
        return isinstance(found, str) and bool(found)
    return isinstance(found, dict) and all(found.get(c) for c in plural_forms(lang))


def missing(lang: str) -> list[Entry]:
    entries, _ = extract()
    return [e for e in entries if not is_done(lang, e)]


def check_entry(entry: Entry, text: object) -> str | dict[str, str] | None:
    """`text` (a string, or for a plural a {category: string}) if it passes `check`, else None."""
    if entry.other is None:
        return check(entry.source, text)
    lang_forms = text if isinstance(text, dict) else {}
    cleaned = {c: check(entry.source, v, other=entry.other) for c, v in lang_forms.items()}
    return cleaned if cleaned and all(cleaned.values()) else None


# ------------------------------------------------------------------ for templates


@pass_context
def t(ctx, text: str, **values) -> str:
    return tr(ctx.get("ui_lang", SOURCE_LANG), text, **values)


@pass_context
def tn(ctx, one: str, other: str, n: int, **values) -> str:
    return trn(ctx.get("ui_lang", SOURCE_LANG), one, other, n, **values)


def th_for(lang: str, text: str, **values) -> Markup:
    """`t` for a sentence that holds markup, usually a link built in the template and passed as a
    `{placeholder}`: the sentence is trusted text from the catalog, the values are escaped
    unless they are already markup."""
    found = catalog(lang).get(text)
    template = found if isinstance(found, str) else text
    try:
        return Markup(template).format(**values)
    except (KeyError, IndexError, ValueError):
        return Markup(text).format(**values)


@pass_context
def th(ctx, text: str, **values) -> Markup:
    return th_for(ctx.get("ui_lang", SOURCE_LANG), text, **values)


@pass_context
def num(ctx, n: int) -> str:
    """A whole number grouped the way the page language writes it (1,234 / 1 234)."""
    from babel.numbers import format_decimal

    return format_decimal(n, locale=locale(ctx.get("ui_lang", SOURCE_LANG)))


@pass_context
def date_label(ctx, month: int, day: int) -> str:
    from . import dates

    return dates.label(month, day, ctx.get("ui_lang", SOURCE_LANG))


@pass_context
def tag_name(ctx, slug: str) -> str:
    """A tag's name (`culture`); the catalog holds the slugs like any other string."""
    return tr(ctx.get("ui_lang", SOURCE_LANG), slug)


@pass_context
def month_title(ctx, month: int) -> str:
    from . import dates

    return dates.month_name(month, ctx.get("ui_lang", SOURCE_LANG))


@pass_context
def month_abbr(ctx, month: int) -> str:
    from . import dates

    return dates.month_abbr(month, ctx.get("ui_lang", SOURCE_LANG))


@pass_context
def weekday_heads(ctx) -> list[str]:
    from . import dates

    return dates.weekday_heads(ctx.get("ui_lang", SOURCE_LANG))


@pass_context
def country_name(ctx, code: str, english: str = "") -> str:
    """A country's name in the page language (Babel/CLDR), else the site's English name."""
    lang = ctx.get("ui_lang", SOURCE_LANG)
    if lang != SOURCE_LANG:
        name = locale(lang).territories.get(code)
        if name:
            return name
    return english or code


GLOBALS = {
    "t": t,
    "th": th,
    "tn": tn,
    "num": num,
    "date_label": date_label,
    "tag_name": tag_name,
    "month_title": month_title,
    "month_abbr": month_abbr,
    "weekday_heads": weekday_heads,
    "country_name": country_name,
}
