<!--
Add a bullet point per notable change as you work. `uv run invoke release`
turns everything below this comment into the GitHub release notes for the
next tag, then empties this file back to just this comment.
-->
- Fruit and Vegetable of the Day: Chestnut moves to 1 January and Jujube to 15 January, so it no longer shares an event with Emoji of the Day's Chestnut. Re-run `ct calendar import seed/calendars/fruit-and-vegetables.json`.
- `/today.json`: today's events in one or more public calendars (Official by default) for a phone home screen widget, with `?calendars=`, `?tz=` and `?date=`.
- Subscribe to calendars and see today's events from just those on `/mytoday` (Subscribe button on every calendar page, "My today" in the account menu). `/mytoday.json` serves the same to a linked phone with its token.
