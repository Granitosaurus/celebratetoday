<!--
Add a bullet point per notable change as you work. `uv run invoke release`
turns everything below this comment into the GitHub release notes for the
next tag, then empties this file back to just this comment.
-->
- Translations data model (schema v5): `source_lang` on events and calendars, a `translations` table (machine / proposed / approved / rejected), and `?lang=` on pages, `/today.json`, `/mytoday.json` and the watch export, falling back from approved to machine to the source text. English, Lithuanian and Thai in `config.LANGUAGES`.
- Local names for the public holidays in Lithuanian and Thai (from python-holidays), loaded as approved translations with the new `ct translations import seed/translations/holidays.json`.
- Translation proposals: signed-in people propose translations of any event or calendar they can see (`/translate/...`); owners review their own on `/my/translations`, admins review library events and site calendars on `/admin/translations`. Approved beats machine. Owners and admins are approved at once, others are limited to `CT_TRANSLATIONS_PER_DAY` (200) a day.
- Language selection (schema v6): every page also lives under `/lt/...` style URLs with canonical and hreflang tags, and one resolver picks the content language everywhere: `?lang=` or the URL prefix, then the account's saved language, then a cookie, then Accept-Language, then English. A footer picker saves the choice to the account or a cookie. Linked phones and watches read in their owner's language unless they ask for another.
- The interface itself can be translated (Lithuanian first, Thai next), and a language menu (a globe, with the current language) sits in the header next to the light/dark toggle. The site is offered in English, Lithuanian and Thai for now.
- The image now ships `seed/translations/`, so the translated interface is actually served in production.
