<!--
Add a bullet point per notable change as you work. `uv run invoke release`
turns everything below this comment into the GitHub release notes for the
next tag, then empties this file back to just this comment.
-->
- Name day calendars no longer carry the 📛 emoji (events or calendars).
- `ct calendar import` now syncs a curated calendar to its spec: set events take the spec's emoji (and other fields when no other calendar holds them), and events removed from the spec leave the calendar and are deleted when orphaned. Events from other sources are never touched. Set events without an emoji no longer count as "No emoji" in the admin.
