# Translating the interface text

The fixed text of celebratetoday.app (buttons, headings, labels, short messages), not event
content (that has `seed/translations/machine/GUIDE.md`). `celebratetoday/ui.py` explains the
mechanism. The pipeline:

```
ct ui export todo/ --langs lt     # writes todo/lt.jsonl with the strings lt still lacks
# fill `text` of every row
ct ui import todo/ --origin machine:claude-code
ct ui check                       # catalogs against the templates
```

Each row is `{lang, id, source, where, text: ""}`. `where` is the template and line the string
comes from, for context: open it if the meaning is unclear. Keep `id`, set `text`. A **plural**
row also has `plural` (the English plural form) and `forms` (the plural categories of the
language, e.g. `["one", "few", "many", "other"]`); its `text` is an object with one string per
category: `{"one": "...", "few": "...", "many": "...", "other": "..."}`. Use the language's real
plural rules for the number in `{n}` (CLDR): Lithuanian `one` is 1, 21, 31; `few` is 2-9, 22-29;
`many` is fractions; `other` is 0, 10-20, 30. A form may leave out `{n}` only if the language
naturally says so ("a calendar").

## Rules

- **Placeholders** like `{n}`, `{date}`, `{name}`, `{link}` stay exactly as written, the same set
  as the source, in whatever position the language needs. Don't translate what is inside the braces.
- A `{link}` (or `{license}`, `{owner}`) stands for a link the page builds from another string;
  write the sentence around it so the link works in the new word order.
- Natural wording a native speaker would use on a website; not word for word. Buttons and
  menu items are short imperatives or nouns (`Log in`, `Save`), headings are plain titles.
- Keep punctuation and symbols of the source (`→`, `↗`, `·`, a final full stop) unless the
  language writes them differently. No quotation marks or notes around the translation.
- No HTML, ever. Don't add markup the source doesn't have.
- **Keep it short**: these sit in buttons and on small screens. Don't make it much longer than the English.
- Names that stay as they are: `Pebble`, `Mastodon`, `Bluesky`, `GitHub`, `AGPL-3.0`, `JSON`,
  `emoji` (use the language's established word where there is one).
- "Event" means a special day in the library, "calendar" a collection of them: be consistent
  within a language (one word for each, throughout). "Library" is the site's collection of
  events, not a book library.
- Tag names (`culture`, `history`, ...) and their descriptions are short lowercase words;
  keep them lowercase unless the language capitalizes such words.

## Messages from the server

Rows whose `where` is a `.py` file are sentences the server shows after an action (a green or red
box at the top of the next page, or an error under a form). They are complete sentences, often
with a count or a name in `{braces}` (`{n}`, `{title}`, `{name}`): keep the placeholders and let
the sentence read naturally around them. `{title}` and `{name}` are names the user typed; leave
them as they come. A plural row (`{n} event || {n} events`) works as above. Some messages tell the
person what to do next ("Come back tomorrow!"): keep the friendly tone.

`{device}` and `{app}` (e.g. "Pebble watch", "Pebble app") are English product names inserted as
they are; write the sentence so that works.

## Checks (what import rejects)

Empty; placeholders that differ from the source's; added `<` or `>`; longer than three times the
source (+40 characters); a plural without all of its forms. Nothing checks the language, so
read a sample of what you wrote before importing.
