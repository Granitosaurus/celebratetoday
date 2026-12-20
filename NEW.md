<!--
Add a bullet point per notable change as you work. `uv run invoke release`
turns everything below this comment into the GitHub release notes for the
next tag, then empties this file back to just this comment.
-->
- Translations data model (schema v5): `source_lang` on events and calendars, a `translations` table (machine / proposed / approved / rejected), and `?lang=` on pages, `/today.json`, `/mytoday.json` and the watch export, falling back from approved to machine to the source text. 22 languages in `config.LANGUAGES`.
- Local names for the public holidays in 22 languages (328 names, from python-holidays), loaded as approved translations with the new `ct translations import seed/translations/holidays.json`.
