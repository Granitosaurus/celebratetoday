# Translating celebratetoday.app texts

For whoever fills the chunks that `ct translate export` writes (Claude Code, or a person).
`celebratetoday/translate.py` explains the pipeline; this is the brief for the translator.

## The job

```
ct translate export todo/ --langs lt --deck international --fields name   # chunks of 200
# fill `text` in every row of todo/*.jsonl (one chunk per translator is fine)
ct translate import todo/ --origin machine:claude-code                # checks, then stores
```

Each line is `{lang, id, field, deck, country, source, text}`. Keep `lang` and `id` as they
are, set `text` to the translation of `source`, and write the file back as JSONL (one object
per line, `ensure_ascii=False`). Leave a row's `text` empty if you can't translate it; import
skips it and a later export asks again. Never put the English source in `text`.

`lang` is a code from `config.LANGUAGES` (`lt` Lithuanian, `th` Thai).
`field` is `name` or `title` (a short title), `description` or `blurb` (one or two sentences).
`deck` is the calendar the text is from and `country` the event's ISO country code, `WW` for
worldwide: both are context only.

## Rules

- Natural, idiomatic target language that a native speaker would write; not word for word.
- As short as the English, or shorter: these show on a small watch screen.
- A `name` is a title: no full stop, capitalised the way the language writes titles.
- A `description` or `blurb` is one or two plain sentences, same facts, nothing added.
- Proper names of people, places, companies and works: the established form in the target
  language if one exists, else keep the original. If a fact rests on an English name or
  wordplay, give the English name in brackets once.
- Words quoted in another language (a holiday's own name, "jmeniny", Cyrillic) stay as written.
- Keep years, codes such as U+1F386, version numbers and times exactly. Other numbers and
  dates may use local formatting (2,5 mln; 22 September in local order), same values.
- **"National ... Day" and other country-bound names.** About half the library is
  "National X Day" from the US (`country` `US`; also GB, IN...). Do not translate "National"
  into the language's word for it: "Narodowy Dzień ..." reads as the reader's own nation's
  day. Drop it: "National Pizza Day" -> "Picos diena" (Lithuanian). Keep the country only
  when the day is about that country itself ("National Day of Mexico").
  `country` `WW` days that say "World" or "International" keep that word.
- **Names that are a command.** "Hug a Newsperson Day", "Take the Stairs Day", "Spread
  Goodness Day": the verb is an order, and most languages can't put a command in front of
  "day" ("Lipk laiptais diena" is not Lithuanian). Name the act with a noun phrase instead
  ("Lipimo laiptais diena", "Gerumo skleidimo diena"). Only if the language has no such noun
  form, put the command in quotation marks before "day".
- **Don't calque a name that means something else** in the target language. "Boxing Day" is
  the day after Christmas, not a day for boxers; use the language's own term for that holiday
  (Lithuanian: "Antroji Kalėdų diena"), or keep the English name when there isn't one.
- "Library" in a blurb means the site's collection of events, not a book library.
- Plain text: no quotes, notes or explanations around the translation.

## Descriptions

A `description` is the one- or two-sentence fact under an event's name: what the day marks, who
observes it, and often something to do ("Celebrates ...; serve it at a family meal."). Translate
the whole thing as natural prose in the target language.

- Same facts, same order of ideas; add nothing, drop nothing (no extra context, no opinions).
- Keep the tone: light and a little playful for food and fun days, plain for UN and remembrance days.
- A suggestion after a semicolon ("; wear a tie today to join in") stays a suggestion, in the
  polite form the language uses to address a reader (Lithuanian: plural/polite imperative,
  "Apsirenkite kaklaraištį", or an impersonal "verta ..."). Be consistent within a language.
- Names of people, organisations, places, products and works: the established form in the target
  language if there is one, else keep the original. Titles and organisations such as "UN",
  "UNESCO", "WHO": the language's usual abbreviation (Lithuanian: JT, UNESCO, PSO).
- Numbers, years, times (`02:36 UTC`) and codes (`U+1F956`) stay exactly; dates inside a sentence
  ("the third Monday of January") are written the way the language writes them.
- "National" in the text ("National Pizza Day is...") refers to the day, not the reader's nation:
  see the names rule above.
- Don't start every sentence the same way: "Celebrates ..." is many hundreds of sentences, so
  vary it naturally ("Šventė skirta ...", "Proga pagerbti ...", "Diena, kai ...").
- No full stop is added or removed: if the source ends with one, the translation does (not in Thai).

## Calendars: name days, public holidays, astronomy

- **Name-day descriptions** are built from a template ("Name day in Lithuania, Latvia and Croatia.",
  "Bulgarian name day (имен ден) on Sveti Todor."). Translate the template once and apply it
  everywhere identically; country names in the language's usual form (Lithuanian: Lietuvoje,
  Latvijoje, Kroatijoje, Čekijoje ...; use the locative, "Vardadienis Lietuvoje ir Latvijoje.").
  The local word for the custom stays in brackets as given (имен ден, vardadienis, jmeniny).
  Names after "on" (Sveti Todor, Vasilyovden) are not translated; transliterated saints'
  days keep their form.
- **Public holidays**: the holiday's own name is given in the source ("Ден на Освобождението in
  Bulgarian."); keep that name as written and translate the rest. Historical facts stay exact.
- **Astronomy and moon**: names such as "New Moon", "Full Moon", "Perseids", "Total Solar Eclipse"
  use the language's established astronomy terms (Lithuanian: Jaunatis, Pilnatis, Perseidai,
  visiškas Saulės užtemimas). Keep times (`02:36 UTC`) and degrees exactly.
- Calendar `title` is a short title; `blurb` one or two sentences, like a description.

## Thai

- **No full stop** at the end, whatever the source does; separate sentences with a space. No
  space between the words of a sentence. No ครับ/ค่ะ/นะคะ. Arabic digits, never Thai ones.
- **Years stay in the Common Era**, as in the source: "ปี 1846" or "ค.ศ. 1846", never พ.ศ.
  Decades: "ทศวรรษ 1860"; centuries: "คริสต์ศตวรรษที่ 19".
- **Names of days** start with "วัน": World X Day "วัน...โลก", International X Day "วัน...สากล",
  awareness "วันตระหนักรู้เรื่อง...", appreciation "วันขอบคุณ...", remembrance "วันรำลึก...",
  Independence Day "วันประกาศเอกราช", National Day (of a country) "วันชาติ...". Use the
  official Thai name where one exists (วันสตรีสากล, วันสิ่งแวดล้อมโลก, วันงดสูบบุหรี่โลก). US
  "National X Day" is "วัน..." without "แห่งชาติ". Weeks and months: "สัปดาห์...", "เดือน...".
- **Thailand's own days** take their official names (วันแม่แห่งชาติ, วันจักรี, วันฉัตรมงคล), and
  texts about the Thai royal family are written in formal, respectful Thai (ราชาศัพท์).
- An event is "วันสำคัญ", a calendar "ปฏิทิน", a name day "วันชื่อ", the UN "สหประชาชาติ" (WHO
  "องค์การอนามัยโลก"), the Moon "ดวงจันทร์", new moon "จันทร์ดับ", full moon "จันทร์เต็มดวง".
- Suggestions ("; bake one today") are friendly and impersonal: "ลอง...", "ชวน...", not "จง...".
- Foreign names: the established Thai transliteration (Royal Institute style), else keep the
  Latin spelling. Don't invent Thai names for animals and plants: use the common Thai name if
  there is one, else the transliterated English name with its kind in front (นก..., ปลา...).

## Checks (what import rejects)

Empty; longer than the column cap (`services.TRANSLATION_MAX`) or more than twice the source
(+40 characters); a year, number of 3-4 digits or U+ code of the source missing. Nothing
checks the language or the rules above, so read a sample of what you wrote before importing.
