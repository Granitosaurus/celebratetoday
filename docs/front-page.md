# Front page rules and style guide

What the front page shows, where each event belongs, and how the page looks. The owner sets
these; code and new content follow them. Change a rule here first, then the code. NOTES.md
says how the code implements them.

## What the site is for

Something worth celebrating, every day of the year. The front page is a cheerful newspaper
for today: it should make a visitor smile, learn one thing, and find a day worth marking.

## Content rules

### What may lead the front page

- **Celebrations, curiosities and good causes.** Fun days, food and nature days, science and
  culture, awareness days with a hopeful angle.
- **Remembrance days are welcome** (decided 2026-12-22): Holocaust remembrance and other
  days for victims and survivors mark our collective resolve to overcome and to remember.
- **Kept out** (they may still exist in the library, on day pages and in people's own
  calendars). The focus is war, politics and religion:
  - **Religious days** (decided 2026-12-22). Religion is not treated as celebratory. They are
    kept out of International Days entirely and live only in the calendar of a country that
    marks them, mostly as its public holidays.
  - **Military, royal and political days**: out of International Days always. A country's
    calendar keeps them only when they are official there, i.e. public holidays (tag
    `holiday`); unofficial ones stay out.
  - Celebrations of war and bad history in general, including in future history sets
    (Positive History).

### Which calendar an event belongs to

| Event | Calendar |
|---|---|
| Marked worldwide (scope `WW`), not religious | **International Days** |
| Marked worldwide and religious | no site calendar (library only) |
| Marked in one country, religious or not | **that country's calendar** ("Lithuania", "United States") |
| Military, royal or political, in one country | its country's calendar only if a public holiday there |
| Military, royal or political, worldwide | no site calendar (library only) |
| A public holiday (a day off by law) | its country's calendar, tagged `holiday` |
| A themed daily pick (animal, city, emoji, flower, fruit, mushroom) | its "of the day" calendar, unchanged |
| A name day | that country's name-day calendar |

- A country calendar mixes official holidays with popular unofficial days. That is wanted:
  be generous with content and let ranking pick the best for the front page.
- US "national days" have no authority behind them (most were started by a company, charity
  or fan). They are fine as content, but scoped to the United States, never worldwide.
- Generated or invented days (an LLM's "Stork Return Day") must be marked as generated and
  reviewed by the owner before they go public. They never go in International Days.

### Calendar tags

Four tags say what kind of calendar a site calendar is, and `/calendars` filters by them:
Of the day (`oftheday`), Countries (`national`), Name days (`namedays`), Sky (`sky`).

- One per calendar, and never a topic such as food or nature: events have tags for that.
- A new tag needs at least two calendars. International Days and people's own have none.

### Ranking

- The most liked events lead; ties go to popularity (how many Wikipedias cover the day, from
  Wikidata), then name.
- Prefer an event with a write-up: a bare name makes a poor headline.

## Layout (top to bottom)

1. **Ears**: day of the year and days left; today's celebration count. Useful metadata
   only, never newspaper role-play.
2. **Masthead**: the sparkle mark and the motto. The title always links to `/` (today's
   paper), on the front page too, so it resets a `?date=` page.
3. **Today's stories** (left): today's International Days events, one at a time, with
   "‹ 1 / 4 ›" (or a swipe) to step through them in place. The lead, the first with a
   description, shows first. Below, a list named after the calendar has them all (up to 11) with
   the one on show highlighted. Other calendars' events never join them; picking one there shows it above, and its headline leads to its page. When International Days
   has nothing that day (38 days today), they come from the visitor's country calendar (by
   interface language), else the first country in the row; their kicker then names and
   links that calendar, and that country leaves the row below so nothing shows twice.
   Tomorrow's teaser falls back the same way.
4. **Almanac** (right): the sky report (moon phase plus the Astronomy calendar) and name days
   by country with arrows, the interface language's country first.
5. **Country row**: three of today's events from one country calendar, arrows to step
   through countries. The interface language's country comes first (en: United States,
   lt: Lithuania, th: Thailand), then the rest by name. Only today's events; countries with
   nothing today are skipped, and the row disappears when none has anything. A row with fewer
   than three events fills the gaps with muted, story-shaped invitations: the first gap asks
   for a day in that country on that date (the new-event form opens with both filled in),
   the second for a day of your own.
6. **Of the day**: one card each for Animals, Fruit, Mushrooms, Flowers, Emoji and Cities, in
   that order. A wide screen shows four, and arrows move the row on by one, wrapping around;
   in two columns (tablets, phones) all six show and there are no arrows. The heading leads to
   every calendar of that kind (`/calendars?tag=oftheday`).
   Explicit curated calendars, never dynamic picks. A card shows the calendar's first
   event of the day with "1 / 5 ↑ ↓" to step through the rest (they slide in vertically),
   and has the like button like every other story.
7. **The month** as a crossword, **Add yours** notices, **Browse calendars** classifieds
   (International Days first; name-day and country calendars are one ad each, leading to
   their tag on `/calendars`).
8. **Tomorrow's edition**: a teaser of tomorrow's International Days events.

A section whose calendar doesn't exist or has nothing today is left out, never shown empty.

## Style

- **One muted light theme**, newsprint. No dark mode toggle.
- **Paper**: the baked texture tile. Any relief stays subtle; legibility wins.
- **Emoji are printed images** (halftone in four muted inks, `emoji_img`), never the
  visitor's emoji font, so every device sees the same page.
- **Type**: display serif for headlines, label caps for kickers, body serif. Self-hosted
  fonts only (CSP).
- **Kickers** say where a story comes from: country and tags for a story, the calendar
  name for a calendar section. Don't repeat what the section heading already says.
- **Everything clickable looks clickable**: headlines (› marker), calendar kickers, blue "→"
  links, classified ads. "✂ Clip" means into my calendar (Clippings, or the last one used).
- **Language**: every string goes through the UI catalog; Lithuanian ships with every
  change, Thai once it starts. Content text is translated with the translation memory.
- **No inline scripts or styles** (CSP). Interactive parts work without JavaScript first
  (arrows are links), then get enhanced.

## Open questions

- None right now. Add new ones here before building on an assumption.
