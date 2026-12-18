<!--
Add a bullet point per notable change as you work. `uv run invoke release`
turns everything below this comment into the GitHub release notes for the
next tag, then empties this file back to just this comment.
-->
- New curated calendar **Cities** (`seed/calendars/cities.json`): three cities a day, every
  day but Feb 29, 1,095 cities from 243 countries and territories, each with one short fact
  checked against its English Wikipedia article. Each day mixes three world regions. Load it with `ct calendar import seed/calendars/cities.json`.
- New curated set **Animals**: five animals on every day of the year (1,825), each with one
  short fact, from `seed/animals.jsonl` via `scripts/animals.py`. A few sit on their own
  awareness day (World Lion Day, World Penguin Day).
- New curated set **Fruit and Vegetable of the Day** (`seed/calendars/fruit-and-vegetables.json`): 366 plant foods, one per day including 29 February, each with a short fact checked against its Wikipedia article (linked as the event URL). Load it with `ct calendar import seed/calendars/fruit-and-vegetables.json`.
- New curated calendar **Emoji of the Day** (`seed/calendars/emoji-of-the-day.json`).
- New **public holiday** calendars for twelve countries (BG, CZ, EE, FI, GR, HR, HU, LT, LV, PL, SE, SK), `seed/calendars/holidays-*.json`.
- New **name day** calendars for ten countries (BG, CZ, EE, GR, HR, HU, LT, LV, PL, SK), `seed/calendars/namedays-*.json`.
