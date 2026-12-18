<!--
Add a bullet point per notable change as you work. `uv run invoke release`
turns everything below this comment into the GitHub release notes for the
next tag, then empties this file back to just this comment.
-->
- Day view: sort selector (most liked, newest, A–Z) and the event total next to the day heading.
- Calendar widget on /events no longer prints per-day counts (shading and tooltip stay).
- New minimal /today page: today's events by browser time, no calendar or filters.
- Calendars with no emojis no longer say "empty for now".
- Fruit and Vegetable of the Day: Chestnut moves to 1 January and Jujube to 15 January, so it no longer shares an event with Emoji of the Day's Chestnut. Re-run `ct calendar import seed/calendars/fruit-and-vegetables.json`.
