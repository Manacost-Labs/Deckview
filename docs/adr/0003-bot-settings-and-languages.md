# ADR 0003: One look resolver, one settings tree, two languages

- **Status:** accepted
- **BotForge:** 1.8.0
- **Date:** 2026-12-23
- **Builds on:** ADR 0001

## Context

Settings lived in `deckview/bot/application.py`: about 50 callback prefixes,
separate handlers for a person and for a group, and a cache key built from the
owner id and a revision counter. The same deck could get a different title font
in a private chat and in a group. Texts existed only in Russian.

## Decision

1. `services/image_theme.py` is the only place that answers "how does this
   picture look and which language does it speak". A group value `inherit`
   follows the administrator who connected the group, never the sender.
2. The cache name of a look is a digest of what is drawn. Equal looks share a
   render; the owner and the number of edits do not matter.
3. Personal and group settings are the same screens and handlers. The callback
   is `set:<action>:<name>:<chat>:<value>`, `chat` is 0 for a person. Buttons of
   earlier releases (`settings_*`) open the current settings.
4. Texts stay next to the code as `tr("русский", "English")`. The active
   language is a context variable set by `LanguageMiddleware` for an update and
   by the worker for a job. `asyncio.to_thread` keeps it, `run_in_executor`
   does not.
5. Class and mode names stay Russian in storage, statistics and publishing and
   are translated only when they are shown.
6. The card-art language is a separate setting. English art comes from the
   English folder of the same HQ source and falls back to the Russian card. The
   snapshot job downloads Standard cards ahead, because the first request for a
   picture can take longer than a render may wait.
7. Administrator commands (`/stat`, `/broadcast`, `/publish`, `/wp_test`,
   `/health`) stay Russian.

```mermaid
flowchart TD
    H["/settings"] --> D["Deck image look"]
    H --> L["Language: bot and cards"]
    H --> G["My groups"]
    G --> C["One group"]
    C --> D2["Deck image look"]
    C --> B["Deck buttons"]
    C --> K["Commands"]
    C --> L2["Language"]
    D --> O["Font, size, dust, mana curve, bottom art"]
    D --> S["Own background: upload, gradients, blur"]
    D --> M["My designs"]
    D2 --> O
    D2 --> S
    D2 --> M
```

Every screen below the first one ends with a way back, and a prompt for a file
or a text has a cancel button.

## Consequences

- A new option needs one column, one entry in `bot_settings` and one label; it
  appears for people and groups at once.
- A text cannot exist in one language only, but there is no separate file for
  translators.
- Render-cache keys changed, so the first request for each deck after the
  release is drawn again.
- `tests/telegram_stub.py` runs these screens through the real dispatcher and
  checks Telegram's limits.
