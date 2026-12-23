# Generated emoji art (exploration, 2026-12-22)

Status: **built, with Claude drawings** (see NOTES.md "Event drawings"). Below is how we got
there. The first plan was to use an image model, paused while the idea was spun off into a
separate project (`~/projects/newmoji-web`, an open "emoji for
every species" set keyed by Wikidata Q-ID). celebratetoday would become a consumer of that set.

**Update, same day:** trying a second route here, SVGs drawn by Claude Code, with
`scripts/draw_events.py` (Opus spec, Sonnet drawing; method from newmoji-web's
`data/trial-svg`). In that test Sonnet's drawings held up next to Opus's at under half the
cost: about $0.17 each at API prices, plus $0.04 for the spec. It runs on the Claude
subscription; paid per image, FLUX below is about 20 times cheaper. Drawings get a real transparent
background, stay editable, and are checked by the model in their printed form.

Pilot (`--pilot`, the 8 bake-off events plus 5), first run: 8 of 12 drawings usable, at about
$0.16 per event, and Chestnut correctly skipped. **Decision: use Claude drawings**, with FLUX as
a fallback for subjects Claude can't get right. The weak ones (cock-of-the-rock, sarus crane,
paddlefish, kohlrabi) had the wrong outline or looked like something else by accident. So the
spec now lists proportions, every drawing gets a check that starts blind, and a failed one is
redrawn once by Opus. Rejected twice = keeps its emoji.

Second run: the check failed all four weak ones plus honeyeater, rambutan and lamington, and
passed the other five. After the restart all 12 are approved, ten drawn by Sonnet and two
(cock-of-the-rock, kohlrabi) by Opus on the redraw. Average with checks and redraws: about $0.37
and under 2 minutes per drawn event at API prices. Known weak spot: the capybara is only OK.

## The problem

Every event has one Pebble-safe key emoji, and the web prints it as a newsprint halftone
(`scripts/press_emoji.py`, see NOTES.md "Printed emoji images"). For themed calendars the
emoji is often a poor fit. In `seed/calendars/animals.json` (1,825 events), **313 birds share
🐦, 172 fish share 🐟, 157 animals share 🐾** (plus 🦎 72, 🐍 59, 🐛 45 ...). The yellow Atlantic
canary is drawn as the blue 🐦. `fruit-and-vegetables.json` has the same issue (🍒 for
rambutan, 🥬 for kohlrabi ...).

## Decision so far

- The web gets optional **generated art**. Pebble keeps the plain emoji (`e` in the export is
  unchanged).
- **Edit the Noto glyph, not text-to-image.** The model gets the event's Noto emoji as a
  reference image plus a one-line visual brief. It keeps the Noto style, perspective and
  shading, and it can change shape as well as colour. A recolour/shader field was rejected:
  colour only, and most mismatches are about shape.
- The halftone press evens out style differences. Generated images go through the same
  `press()` (a white background = no ink, so they need no alpha).
- Shortlisted alternative: Wikidata P18 photos through the press, which look like real
  newspaper photos. The costs are CC-BY-SA attribution and messy backgrounds.

## Bake-off (OpenRouter, $1.38 total)

8 events × the models below. Briefs were written by hand. Sheets: `canary.webp` (12 models),
`sheetA.webp` (canary, cock-of-the-rock, sarus crane, paddlefish), `sheetB.webp` (capybara,
Jackson's chameleon, rambutan, kohlrabi). Each cell shows the raw output over the pressed one.

| Model | $/img | Verdict |
|---|---|---|
| **black-forest-labs/flux-3-image-klein** | 0.009 | **Pick.** 8/8, the closest to Noto, pure white background. The chameleon got 1 horn, not 3. |
| meta/muse-image-2 | 0.010 | 8/8, slightly softer. A good second candidate. |
| microsoft/mai-image-2.7-flash | 0.011 | 8/8, sometimes exaggerates features (spiky chameleon). |
| bytedance-seed/seedream-5-0-flash | 0.018 | 8/8, best on the hard ones (paddlefish, chameleon). |
| google/gemini-3.1-flash-lite-image | 0.034 | Good, but 3× the price and draws tall subjects small. |
| openai/gpt-image-2.5-flare (quality low) | 0.015 | Good drawings, but an **off-white background** prints as a grey box. It would need keying. |
| qwen/qwen-image-2.1-turbo | 0.018 | Stays too close to the reference (the gecko didn't become a chameleon). |
| black-forest-labs/flux.2-klein-4b | 0.017 | Often returns the reference unchanged. |
| krea/k3-edit, openai/gpt-image-2.6-flare, qwen/qwen-image-3, google/gemini-2.5-flash-image | 0.033–0.08 | Tried on the canary only: no better than the cheap ones. |

Findings:
- A useless reference still works: 🐾 paws → a correct capybara in Noto style.
- **The press dulls colour.** Brilliant orange prints as rust, and yellow-green as olive. That
  comes from the four muted inks in `press_emoji.INKS` and applies to the normal emoji too. If
  colour matters (canary!), consider stronger y/m inks.
- Models only know popular species. Obscure ones (honeyeaters, salamanders) will look
  plausible but be wrong. Next experiment: add a CC-licensed iNaturalist/Commons **photo as a
  second reference** (flux-3-klein takes up to 10).

## OpenRouter notes

- The key is `CT_OPEN_ROUTER_KEY` in `.env` (test account, $10 credit).
- There are two endpoints:
  - `POST /api/v1/chat/completions` with `modalities: ["image"]` (or `["image","text"]` for
    google/openai) and the reference as an `image_url` content part. The image comes back at
    `choices[0].message.images[0].image_url.url` (a data URL). Works for the gemini models,
    flux.2-klein-4b and seedream.
  - `POST /api/v1/images` with `{model, prompt, input_references: [{type: "image_url",
    image_url: {url: data-url}}], aspect_ratio: "1:1"}`. The image is at `data[0].b64_json`.
    Image-only models (gpt-image, qwen-image, flux-3, krea, mai, muse) return 404 on chat.
- `usage.cost` (USD) is in both responses. FLUX 3 rejects `quality` with a 400: send it only
  to openai.
- To find edit-capable models, use `GET /api/v1/images/models` and look for
  `supported_parameters.input_references`.

## Design sketch, if built here

Since superseded by the spin-off idea. It is kept here in case celebratetoday does its own:
- An LLM step like `scripts/enrich.py` (`claude -p --model haiku`) flags events where the
  emoji doesn't fit and writes a visual brief. Only those events get art.
- The `event_art` table holds `event_id, base_emoji, brief, model, file (content hash), status
  pending/approved/rejected`. **Key on base_emoji**, because `calendar_events.emoji` can override
  an event's emoji: show the art only when the emoji being displayed is the one it was made from.
- Generate 2 candidates per event (flux-3-klein + muse-image-2, ~$0.02) and pick one in an
  admin review queue.
- Generated sources can't be rebuilt, so they can't be gitignored build output. Store them on
  the data volume or in object storage. Generalise `press_emoji.py` to press any RGBA source,
  and have `emoji_img()` check for art first.
- Cost: all 313 birds ≈ $6, all 1,825 animals ≈ $35.

**With the spin-off**, replace `event_art` with a `wikidata` Q-ID column on events (the
animals and fruit calendars come from Wikidata-shaped data anyway). Look up art from the
newmoji set by Q-ID and fall back to the emoji.

## Files

- `bake.py`: the bake-off runner. Paths are hardcoded: the repo and the pinned Noto font in the
  nix store (sha256 matches flake.nix). It reads the key from `.env`. Run it with
  `uv run --group press python docs/design/emoji-art/bake.py --out <dir> --models a,b --events canary,...`.
- `sheet.py`: builds a contact sheet from a bake-off output directory.
