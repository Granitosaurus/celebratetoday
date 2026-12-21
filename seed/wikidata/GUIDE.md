# Reviewing Wikidata observances

You get a JSONL chunk of Wikidata items (holidays, observances, world days, awareness days
with a fixed day). For every row, fill the empty fields and save the file in place, one JSON
object per line. Then run `uv run python scripts/wikidata_observances.py check <dir>` and fix
whatever it reports. Read `docs/front-page.md` first: it is the owner's policy and wins over
anything here.

Be **generous**: the owner wants more content rather than less, ranked by popularity and
likes. Keep anything a person could plausibly enjoy marking, including obscure, niche and
silly days (Spreadsheet Day, World Vegan Burger Day). Drop only real duds and what the policy
keeps out. When you truly can't tell, mark it `unclear` with a note: the owner decides those
on a review page. Don't overuse it: aim for under 1 in 10.

## What each row gives you

`qid`, `en` (English label, may be empty or clumsy), `wd_description` (Wikidata's terse
description), `dates` ([[month, day], ...]), `countries` (ISO codes from Wikidata; often
missing even for national days), `wd_religious` / `wd_public_holiday` (Wikidata's flags,
incomplete), `sitelinks` (how many Wikipedias cover it: popularity), `enwiki` (English
Wikipedia title), `library_same_day` (our existing events on those dates, for duplicates).

Use what you know about the day as well; you may not browse.

## Fields to fill

| Field | Value |
|---|---|
| `decision` | `keep`, `drop` or `unclear` |
| `reason` | for `drop`: `religious`, `military`, `political`, `ancient`, `defunct`, `movable`, `duplicate`, `dud`, `sad`, `other` |
| `duplicate_of` | for `reason: duplicate`: the exact name from `library_same_day` |
| `scope` | `WW` if marked around the world (UN/world days, widely shared customs), else the one ISO country code where it is marked |
| `holiday` | `true` only if it is a public holiday (a day off by law) in that country |
| `month`, `day` | the fixed date it is marked on (pick the main one if several) |
| `name` | the English name people use, title case ("International Museum Day"); fix clumsy labels |
| `emoji` | one emoji from the Pebble set (the check tells you if it isn't; no flags) |
| `tags` | 1-6 from the vocabulary below, most fitting first; don't add `holiday`, `holiday: true` does it |
| `description` | 40-300 characters, see Style |
| `note` | for `unclear`: the question for the owner, one line; optional otherwise |

`keep` and `unclear` rows need every field except `reason` and `duplicate_of`.

## Keep or drop

- **Religious** (`drop`, reason `religious`) when the day is worldwide or not tied to one
  country: saints' days, feasts, religious festivals of any faith, days in honour of gods
  (Roman/Greek/pagan festivals too). A religious day that is **a public holiday in one
  country** is kept with that country's scope and `holiday: true` (country calendars keep
  them). Secular customs with religious roots that are now plainly secular (Valentine's Day,
  Halloween) are fine.
- **Military, royal, political** (`military` / `political`): armed forces days, victory
  days, coronations, a ruler's birthday, party or regime anniversaries, independence-war
  battles. Keep them only when they are **a public holiday in one country** (`holiday: true`).
  Never worldwide.
- **Remembrance is welcome**: days for victims and survivors (Holocaust remembrance, days
  against genocide, disappeared people) are kept; they mark our resolve to remember.
  Celebrations of a war or an attack are not.
- **Ancient** (`ancient`): festivals of past civilisations nobody marks today (Roman
  Parentalia). **Defunct** (`defunct`): holidays of countries or regimes that no longer
  exist, or abolished ones.
- **Movable** (`movable`): days whose date changes every year (Easter-based, lunar-calendar
  festivals, "second Sunday of May"). The given date is wrong for most years. Exception: if
  it really is fixed in some country, keep it with that country and date.
- **Duplicate** (`duplicate`): the same day as one in `library_same_day` (same meaning, even
  if named differently: "Day of the Disappeared" = "International Day of the Victims of
  Enforced Disappearances"). Give its exact name in `duplicate_of`. We keep our event and
  take Wikidata's popularity and translations for it.
- **Dud** (`dud`): not a day anyone marks (a one-off event, a film, a list article, a
  municipal anniversary nobody celebrates, a label with no meaning you can work out).
- **Sad** (`sad`): days that only mark a disaster or a death with nothing to remember or
  learn (a ruler's death day). Remembrance days of victims are not this.

## Style for `description`

One or two sentences, present tense, warm and plain, in the voice of the existing library:

- "Celebrates the classic cookie studded with chocolate chips, so bake a batch or share some
  with friends."
- "A United Nations day calling for justice when journalists are killed or attacked, and for
  protecting press freedom."

Say what is marked and, where natural, one thing a person can do. Name the country for a
national day ("Sweden's national day marks..."). No dates, no "annual", no "is celebrated on",
no emoji, no hype. Facts only; if you don't know the origin, don't invent it.

## Tags

food, drink, sweets, animals, plants, nature, environment, weather, space, science, tech,
health, mind, fitness, games, arts, music, film, books, language, history, culture, people,
family, kids, love, community, rights, peace, education, work, money, safety, travel,
transport, home, fashion, humor, faith, military, politics

(`faith`, `military`, `politics` are for the kept public holidays that are religious,
military or political; they keep them out of International Days.)
