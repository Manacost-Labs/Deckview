import os

from db.config import FOLDER
from deckview.i18n import DEFAULT_LANGUAGE
from deckview.infrastructure.async_tools import to_thread
from deckview.integrations.hq_renders import render_paths
from framework import GRequestsDownloader


@to_thread
def download_cards(
    cards, *, deck=False, stale_ids=None, language=DEFAULT_LANGUAGE, budget=None
):
    os.makedirs(FOLDER, exist_ok=True)

    if deck:
        return prepare_deck(cards, stale_ids=stale_ids, language=language, budget=budget)
    cards_api = GRequestsDownloader()
    cards_api.process_cards(cards)


def _localized_paths(ids, stale_ids, language, budget):
    paths = render_paths(ids, stale_ids=stale_ids, language=language, budget=budget)
    if language == DEFAULT_LANGUAGE:
        return paths
    missing = {card_id for card_id in ids if card_id and not paths.get(card_id)}
    if missing:
        # A Russian picture is better than a hole. The card is reported as
        # stale so the mixed deck gets the short cache lifetime and picks the
        # translated picture up as soon as it exists.
        if stale_ids is not None:
            stale_ids.update(missing)
        paths = {**paths, **render_paths(missing, stale_ids=stale_ids)}
    return paths


def prepare_deck(cards, *, stale_ids=None, language=DEFAULT_LANGUAGE, budget=None):
    ids = {str(c.get("cardId") or "").strip() for c in cards}
    paths = _localized_paths(ids, stale_ids, language, budget)
    overrides = {}
    fallback = []
    for card in cards:
        path = paths.get(str(card.get("cardId") or "").strip())
        if path and card.get("slug"):
            overrides[card["slug"]] = str(path)
        else:
            fallback.append(card)
    if fallback:
        GRequestsDownloader().process_cards(fallback)
    return overrides
