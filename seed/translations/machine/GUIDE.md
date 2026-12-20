# Translating celebratetoday.app texts

For whoever fills the chunks that `ct translate export` writes (Claude Code, or a person).
`celebratetoday/translate.py` explains the pipeline; this is the brief for the translator.

## The job

```
ct translate export todo/ --langs lt --deck official --fields name   # chunks of 200
# fill `text` in every row of todo/*.jsonl (one chunk per translator is fine)
ct translate import todo/ --origin machine:claude-code                # checks, then stores
```

Each line is `{lang, id, field, deck, country, source, text}`. Keep `lang` and `id` as they
are, set `text` to the translation of `source`, and write the file back as JSONL (one object
per line, `ensure_ascii=False`). Leave a row's `text` empty if you can't translate it; import
skips it and a later export asks again. Never put the English source in `text`.

`lang` is a code from `config.LANGUAGES` (`lt` Lithuanian, `lv` Latvian, `et` Estonian, `pl`
Polish, `cs` Czech, `sk` Slovak, `hu` Hungarian, `hr` Croatian, `bg` Bulgarian, `el` Greek,
`sv` Swedish, `fi` Finnish, `es`, `pt`, `de`, `fr`, `it`, `ja`, `zh-Hans`, `ko`, `id`, `th`).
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

## Checks (what import rejects)

Empty; longer than the column cap (`services.TRANSLATION_MAX`) or more than twice the source
(+40 characters); a year, number of 3-4 digits or U+ code of the source missing. Nothing
checks the language or the rules above, so read a sample of what you wrote before importing.
