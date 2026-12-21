<!--
Add a bullet point per notable change as you work. `uv run invoke release`
turns everything below this comment into the GitHub release notes for the
next tag, then empties this file back to just this comment.
-->
- Calendars tidied up by scope: **International Days** (was Official, now at `/calendar/international`) holds only worldwide days; every country has its own calendar ("Lithuania", "United States", 64 so far) with its national days and, where we have them, its public holidays, tagged "Public holidays". Run `ct curate` then `ct translate load` after deploying: it renames the old calendars in place.
- Front page: the lead story and "Also today" share the left column, the sky report and name days the right; below, three of today's days from one country calendar at a time, with arrows, starting with the country of your language and skipping countries with nothing that day. Country calendars are one "Countries" ad in the classifieds.
- Fixed: the name days box could show two countries' lists on top of each other.
- Front page: a country with fewer than three days today shows invitations to add one in the gaps; "Of the day" cards step through every animal, city, fruit and emoji of the day with ↑/↓ and have like buttons; the masthead title always goes back to today.
- 1,420 more days from Wikidata: 208 worldwide (International Days now has something on all but 38 days of the year) and national days and public holidays for 228 countries, including a first Thailand calendar. Days are ranked by likes, then by how many Wikipedias write about them. After deploying run `ct wikidata import seed/wikidata/observances.json`, `ct curate` and `ct translations import seed/translations/wikidata.json`.
