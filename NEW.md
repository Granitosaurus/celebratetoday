<!--
Add a bullet point per notable change as you work. `uv run invoke release`
turns everything below this comment into the GitHub release notes for the
next tag, then empties this file back to just this comment.
-->

- Personal access tokens at `/my/tokens` (per-token rate limit; admins can make trusted ones).
- An API at `/api/v1` and an MCP server at `/mcp` for AI agents: search events, get an event
  with its translations, list calendars and their events (or the ones still missing a
  language), propose translations and new events into the review queues. See "API and MCP
  for agents" in the README.
