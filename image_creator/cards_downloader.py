import os

from db.config import FOLDER
from deckview.infrastructure.async_tools import to_thread
from deckview.integrations.hq_renders import render_paths
from framework import GRequestsDownloader


@to_thread
def download_cards(cards, *, deck=False, stale_ids=None):
    os.makedirs(FOLDER, exist_ok=True)

    if deck:
        return prepare_deck(cards, stale_ids=stale_ids)
    cards_api = GRequestsDownloader()
    cards_api.process_cards(cards)


def prepare_deck(cards, *, stale_ids=None):
    ids = {str(c.get("cardId") or "").strip() for c in cards}
    paths = render_paths(ids, stale_ids=stale_ids)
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
