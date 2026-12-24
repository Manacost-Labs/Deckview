# Deckview Changelog

## Unreleased

- The public API lives at `https://api.decks.hs-manacost.ru`; `blizzcore.ru` is
  retired. Over the request limit the API answers 429 with CORS and
  `Retry-After`, so a page can tell it from a network error.
- Standard decks with a Fabled trio (Garona, Broxigar and others) are no longer
  labelled Wild: the parts of a Standard card are Standard too.
- API: an incomplete deck code returns 400 `INVALID_DECK_CODE` instead of 500.
  A code that asks for more than 100 cards is refused before it takes memory.
- Settings: a group change that the rights check held back no longer leaves the
  bot waiting for a file or a name.
- A card picture replaced while it is being read is no longer taken for a
  verified one.
- `github_deploy.sh` reads the check results from `DECKVIEW_CHECK_RESULTS`.
- Dust: the total uses the craft prices of the Manacost Cards API
  (`cache/card-catalog/dust-current.json`, refreshed together with the card
  snapshot). Cards of expansions once treated as free are priced again, the
  current Core set and Zilliax modules are free, sideboard cards count, and new
  prices retire cached images.
- The ×2 badge sits in the gap between rows and no longer covers card stats.
- The mana curve is drawn in the parchment style on parchment images.
- A deck has the same title font in a private chat and in a group. A group
  follows the administrator who connected it, not the sender. Another
  administrator can change the group, but it follows them only if the first one
  has lost the rights or the bot was added again.
- Parchment is the default image style of the bot. People who chose a style, or
  changed any other option of the look, keep theirs.
- API: `/render` without `image_style` now draws parchment too; send
  `"image_style": "classic"` for the former look.
- `/settings` is rebuilt: one tree of screens for a person and a group, a
  preview on every look screen, a way back everywhere, and four switches of a
  group (look, buttons, commands, language). Old buttons open the new settings.
- English: the bot texts, menu and command list, and the cards on the images
  (separate settings, also per group). People whose Telegram is not in Russian
  are offered English at `/start`. The card snapshot job also downloads the
  English pictures of Standard cards, about 100 MB on the first run.
- One slow card picture no longer counts as an outage of the picture source.
- API: `lang=ru|en` for `/render`; unknown values return `INVALID_LANGUAGE`.
- `/profile` in a group never shows the linked Manacost account.
- `/card` shows the official set names; a long flavor text no longer cuts the
  caption in the middle of a tag.
- The native renderer is 0.4.0: ornaments are part of its contract.

- HSReplay decks send the streamer's Twitch login to the site
  (`twitch_login` in `manacost/v1/deck-meta`), so the deck card links the
  Twitch channel. Only a valid login (4–25 of `a-z0-9_`) is sent.
- HSReplay streamer decks are a new feed source
  (`hsreplay_streamer_decks` in `HS_DATA_API_STREAMER_SOURCES`): Standard and
  Wild ranked decks that peaked in Legend top 1000 and every Tavern Brawl deck,
  only when played in the last `HS_DATA_API_STREAMER_STREAM_DAYS` (1) days, so
  older lists are not backfilled. They go through the same curation and dedupe
  by deck code with HSGuru, and link to the HSReplay deck page.
- Standard and Wild streamer decks qualify for the feed from 10 games with a
  winning record. The exclusive lower bound `HSGURU_MIN_GAMES` defaults to 9.
- Tavern Brawl decks publish to the «Потасовка» mode (format `Brawl`) and need
  more than `HSGURU_BRAWL_MIN_GAMES` (5) games. Having no Legend rank, they
  rank with top-500 decks in curation.
- Deck and streamer names are HTML-escaped in the Telegram channel caption.
- More unique decks reach the feed: up to 60 a day (`HSGURU_DAILY_PUBLISH_LIMIT`,
  was 30) and 3 per archetype a day (`HSGURU_ARCHETYPE_DAILY_LIMIT`, was 2). The
  7-day near-copy filter is unchanged.
- The site deck feed now reads the full HSGuru streamer store
  (`/v1/hsguru/streamer-decks`, refreshed every five minutes). It used to read
  the 60-minute snapshot refreshed every three hours. The snapshot remains the
  fallback, and `HS_DATA_API_STREAMER_STREAM=0` turns the new source off.
- New decks are curated by `deckview.services.feed_curation`:
  - a weak archetype (under 48% on HSGuru) needs a top-200 Legend peak;
  - a deck within 3 cards of one published in the last 7 days is skipped;
  - at most 2 decks per archetype a day, 3 per cycle and 30 a day.
  Small samples remain allowed. `cache/hsguru_seen.json` now records each
  deck's archetype.
- The publish mode prefers the source format (Standard/Wild) over the
  renderer's card-base guess, which had labelled Standard decks as Вольный.

- Upload a lighter q85 4:2:0 copy of each new deck render to Telegram
  (~39% smaller on the Reno fixtures); the q92 artifact stays for the render
  cache and downloads. New `telegram_photo_ms` perf field.
- Stopped decoding the Rust JPEG back into pixels on every render; the PIL
  image is now opened lazily (~20 ms saved per render).
- Deck render errors no longer show exception text or `BATTLE_NET_TOKEN` to
  users; the bot and worker share three plain messages from
  `deckview.services.deck_errors`.
- RQ timeouts and stops now replace the "Собираю колоду" status instead of
  leaving it forever.
- Private chats get a hint when a message has no deck code; quoted codes are
  recognised and short `AA…` words in groups no longer trigger renders.
- `/health` is listed only in admin chats and admin `/help`; `/start` in
  groups greets the sender instead of "None".

- Fixed Telegram download buttons expiring with the two-hour temporary render
  directory: new buttons resolve immutable cached artifacts, while existing
  buttons can recover the photo already stored by Telegram.
- Added versioned, immutable 720px WebP preview derivatives for API deck
  renders while preserving the original JPEG for downloads and lightboxes.
- Backfilled previews on warm API cache hits without adding decode work to the
  Telegram render path.
- Added atomic concurrent publication, corrupt-preview recovery, path
  validation, cache telemetry fields, long-lived nginx caching, and regression
  coverage for preview generation and API responses.
